"""A person drives an agent's page on real Chromium, through the Gateway and over the worker's own HTTPS."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from tests.gateway.api.conftest import TEAM
from tests.gateway.browser.conftest import Stand, app_of
from tests.gateway.browser.desk import SESSIONS, client_of
from tests.gateway.browser.fleet import gateway_certificates
from tests.gateway.browser.viewing import closed, serving
from tests.gateway.browser_worker.test_live import proxy
from tests.test_browser_actions import needs_chrome
from websockets.asyncio.client import connect

from web_router_gateway.auth import create_virtual_key
from web_router_gateway.browser import worker_session
from web_router_gateway.browser_worker.__main__ import server_config
from web_router_gateway.browser_worker.browser import browser_opener
from web_router_gateway.browser_worker.session import OnlySession

FORM = "<title>Login</title><input id=user autofocus oninput='document.title = this.value'>"


@pytest.fixture
async def certificates(request: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Path]:
    """The Gateway's certificates for a real worker on ``localhost``, whose pages show the parameter, or ``FORM``."""
    own = gateway_certificates(tmp_path)
    async with proxy(getattr(request, "param", FORM)) as (address, _):
        config = server_config(OnlySession(browser_opener(address), lambda: None), tmp_path / "worker")
        config.host, config.port = "127.0.0.1", 0
        server = uvicorn.Server(config)
        running = asyncio.create_task(server.serve())
        while not server.started:
            await asyncio.sleep(0.01)
        monkeypatch.setattr(worker_session, "WORKER_PORT", server.servers[0].sockets[0].getsockname()[1])
        yield own
        server.should_exit = True
        await running


@pytest.mark.browser
@needs_chrome
async def test_a_person_types_into_the_agents_page_and_the_agent_goes_on(stand: Stand, certificates: Path) -> None:
    agent, backend = (create_virtual_key(stand.rig.engine, team=TEAM) for _ in range(2))
    workers = {"addresses": ["localhost"], "certificates": str(certificates), "minute_usd": 0.002}
    browser = {"enabled": True, "vendors": ["workers"], "workers": workers, "takeover_keys": [backend.kid]}
    app = app_of(stand, browser=browser)
    async with client_of(app, agent.token) as own, client_of(app, backend.token) as other, serving(app) as port:
        path = f"{SESSIONS}/{(await own.post(SESSIONS)).json()['session_id']}"
        await own.post(f"{path}/goto", json={"url": "http://shop.example.com/"})
        code = (await other.post(f"{path}/live-view")).json()["code"]
        async with connect(f"ws://127.0.0.1:{port}/v1/browser/live-view", max_size=None) as socket:
            await socket.send(json.dumps({"code": code}))
            async with asyncio.timeout(20):
                got = [await socket.recv() for _ in range(4)]  # the token, the tab, its size, its picture
            assert json.loads(got[2])["url"] == "http://shop.example.com/" and got[3][:3] == b"\xff\xd8\xff"
            await socket.send(json.dumps({"type": "paste", "tab": 1, "text": "sam@example.com"}))
            await socket.send(json.dumps({"type": "hand_back"}))
            assert await closed(socket) == 1000
        snapshot = await own.post(f"{path}/snapshot", json={})
        assert snapshot.status_code == 200 and "(hidden)" in snapshot.text and "sam@example.com" not in snapshot.text
        assert (await own.delete(path)).json()["state"] == "closed"
