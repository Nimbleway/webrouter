"""What an action answers once its session is ending, or is another key's."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from tests.gateway.browser.conftest import Client, Stand, app_of, opened, until
from tests.gateway.browser.test_mcp import LEAK, URL
from tests.gateway.mcp.conftest import call, refused

from web_router.exceptions import BrowserActionTimeoutError
from web_router.providers.base import AsyncBrowserHandle
from web_router.types_page import PageSnapshot
from web_router_gateway.browser.constants import SESSION_MINUTES
from web_router_gateway.mcp.constants_browser import MSG_ENDED


@pytest.mark.parametrize(("closed", "fails"), [(True, False), (True, True), (False, False)])
async def test_an_action_whose_session_ends_says_so_and_nothing_else(
    gateway: Client, stand: Stand, monkeypatch: pytest.MonkeyPatch, closed: bool, fails: bool
) -> None:
    acting, go_on = asyncio.Event(), asyncio.Event()

    async def snapshot(self: AsyncBrowserHandle, **_: Any) -> PageSnapshot:
        acting.set()
        await go_on.wait()
        if fails:
            raise BrowserActionTimeoutError("steel", self.session_id, "snapshot", LEAK)
        return PageSnapshot(url=URL, tree=LEAK)

    monkeypatch.setattr(AsyncBrowserHandle, "snapshot", snapshot)
    async with gateway() as client, asyncio.TaskGroup() as group:
        session = {"session_id": await opened(client)}
        action = group.create_task(call(client, "browser_snapshot", session))
        await acting.wait()
        stand.steel.gate = asyncio.Event()  # the vendor takes its time to end the session
        if closed:
            closing = group.create_task(call(client, "browser_close", session))
        else:
            stand.clock.now += SESSION_MINUTES * 60
        await until(lambda: stand.steel.releases)
        go_on.set()
        late = await call(client, "browser_snapshot", session)
        for answer in (await action, late):
            assert refused(answer, "invalid_request")["message"] == MSG_ENDED
        stand.steel.gate.set()
        assert not closed or (await closing)["isError"] is False


async def test_another_keys_session_is_answered_as_an_unknown_one(gateway: Client, stand: Stand) -> None:
    app = app_of(stand)
    async with gateway(app) as owner, gateway(app) as other:
        session = {"session_id": await opened(owner)}
        await opened(other)
        foreign = refused(await call(other, "browser_close", session), "invalid_request")["message"]
        unknown = refused(await call(other, "browser_close", {"session_id": "none"}), "invalid_request")["message"]
    assert foreign == unknown and len(stand.steel.running) == 2
