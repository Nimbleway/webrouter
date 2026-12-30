"""What a worker's last, late and refusing answers mean to a session, and that a routing profile means nothing to it."""

from __future__ import annotations

import asyncio
import ssl

import httpx
import pytest
from tests.gateway.browser.conftest import MAY_BROWSE, Clock, Stand
from tests.gateway.browser.fleet import FIRST, Fleet, fleet
from tests.gateway.execution.conftest import SET

from web_router.exceptions import BrowserActionError, PageClosedError
from web_router_gateway.browser import constants
from web_router_gateway.browser.worker_session import WorkerSession
from web_router_gateway.browser_worker import constants as worker_constants
from web_router_gateway.browser_worker import session as worker_module
from web_router_gateway.execution import Grant

__all__ = ["fleet"]


async def test_a_team_whose_routing_profile_cannot_run_still_opens_a_session_on_a_worker(
    stand: Stand, fleet: Fleet
) -> None:
    grant = Grant(SET, methods=MAY_BROWSE.methods, profile="ranked", routing_refused=True)
    _, open_session = stand.browsers(grant, browser=fleet.section())
    session = await open_session()
    assert len(fleet.one.opened) == 1 and not stand.steel.opens
    await session.close()


async def test_a_huge_answer_counts_as_the_last_one(fleet: Fleet, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = Clock()
    session = WorkerSession(FIRST, ssl.create_default_context(), clock)
    await session.open()
    clock.now += 61
    monkeypatch.setattr(constants, "MAX_WORKER_ANSWER", 20)
    with pytest.raises(BrowserActionError, match="too large"):
        await session.read()
    fleet.workers.clear()
    clock.now += 100
    await session.release()
    assert session.lasted == 61


@pytest.mark.parametrize(("status", "logged"), [(500, True), (409, True), (404, False), (204, False)])
async def test_a_close_the_worker_refuses_is_logged_unless_the_session_is_gone(
    fleet: Fleet, caplog: pytest.LogCaptureFixture, status: int, logged: bool
) -> None:
    session = WorkerSession(FIRST, ssl.create_default_context(), lambda: 0.0)
    await session.open()

    async def answering(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(status)

    fleet.answering = answering
    await session.release()
    assert session.released
    assert caplog.messages == ([f"the browser worker {FIRST} did not confirm a session's end: {status}"] * logged)


async def test_the_slowest_goto_still_says_what_the_worker_found(fleet: Fleet, monkeypatch: pytest.MonkeyPatch) -> None:
    scale = 1 / 15  # of the real limits
    for name in ("ACTION_GRACE_SECONDS", "SETTLE_SECONDS", "RELEASE_SECONDS"):
        monkeypatch.setattr(worker_module, name, getattr(worker_constants, name) * scale)
    monkeypatch.setattr(constants, "WORKER_GRACE_SECONDS", constants.WORKER_GRACE_SECONDS * scale)
    checks = iter([0.6 * worker_constants.SETTLE_SECONDS * scale, 60.0])  # slow before the goto, never done after it

    async def settle(_guard: object, **_: object) -> None:
        await asyncio.sleep(next(checks))

    session = WorkerSession(FIRST, ssl.create_default_context(), lambda: 0.0)
    await session.open()
    monkeypatch.setattr(worker_module.NavigationGuard, "settle", settle)
    monkeypatch.setattr(fleet.one.handle, "release", asyncio.Event().wait)
    fleet.one.handle.gate = asyncio.Event()  # the page never loads
    with pytest.raises(PageClosedError) as caught:
        await session.goto("https://example.com/", timeout=0.05)
    assert worker_constants.MSG_UNCHECKED in str(caught.value)
