"""An open session on the operator's own workers, between its agent and a backend that may take it over."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from tests.gateway.api.conftest import TEAM
from tests.gateway.browser.conftest import Stand, app_of
from tests.gateway.browser.fleet import Fleet, fleet
from tests.gateway.browser.test_rest import ONE, documented

from web_router_gateway.auth import create_virtual_key
from web_router_gateway.browser import constants as c
from web_router_gateway.browser_worker import control as worker_control
from web_router_gateway.browser_worker.link import Link

__all__ = ["fleet"]

SESSIONS = "/v1/browser/sessions"
PRESS = {"key": "Enter"}


@dataclass
class Desk:
    """An open session with its agent, and the backend whose key may take it over."""

    agent: httpx.AsyncClient
    backend: httpx.AsyncClient
    path: str
    app: Any
    stand: Stand
    opened: float
    """When it was opened, on the stand's clock."""

    async def give(self, to: str) -> httpx.Response:
        return await self.backend.post(f"{self.path}/control", json={"to": to})

    async def given(self, to: str) -> dict[str, Any]:
        return documented(await self.give(to), "post", ONE + "/control")

    async def ask(self) -> dict[str, Any]:
        return documented(await self.agent.post(f"{self.path}/request-takeover"), "post", ONE + "/request-takeover")

    async def control(self) -> tuple[str, str | None]:
        status = documented(await self.agent.get(self.path), "get", ONE)
        return status["control"], status.get("takeover")

    async def press(self) -> httpx.Response:
        return await self.agent.post(f"{self.path}/press", json=PRESS)

    async def later(self, seconds: float) -> None:
        """Let ``seconds`` pass, a minute at a time, waiting each time until the session holds its next minutes."""
        for step in [60] * int(seconds // 60) + [seconds % 60]:
            self.stand.clock.now += step
            lived = self.stand.clock.now - self.opened + c.EXTEND_SECONDS
            due = lived // (c.BLOCK_MINUTES * c.SECONDS_PER_MINUTE) + 1
            async with asyncio.timeout(5):
                while len(self.stand.holds()) < due and await self.is_open():
                    await asyncio.sleep(0.01)
            await asyncio.sleep(0.03)  # the time to end it, were it idle

    async def is_open(self) -> bool:
        return (await self.agent.get(self.path)).status_code == 200

    async def ended(self) -> None:
        """Wait until the session is over; fail when it goes on."""
        async with asyncio.timeout(5):
            while await self.is_open():
                await asyncio.sleep(0.01)


def client_of(app: Any, token: str) -> httpx.AsyncClient:
    headers = {"Authorization": f"Bearer {token}"}
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://gateway", headers=headers)


@pytest.fixture
async def desk(stand: Stand, fleet: Fleet, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Desk]:
    async def connects(*_: object) -> None:
        """In place of a person's own connection to a real browser."""

    monkeypatch.setattr(Link, "to_person", connects)
    monkeypatch.setattr(worker_control, "idle", connects)
    agent, backend = (create_virtual_key(stand.rig.engine, team=TEAM) for _ in range(2))
    app = app_of(stand, browser=fleet.section(max_minutes=60, takeover_keys=[backend.kid]))
    async with client_of(app, agent.token) as one, client_of(app, backend.token) as other:
        path = f"{SESSIONS}/{(await one.post(SESSIONS)).json()['session_id']}"
        yield Desk(one, other, path, app, stand, stand.clock.now)
        await one.delete(path)
