"""An open while some workers take the call and never answer: a free worker still gets it, and a refusal is free."""

from __future__ import annotations

import asyncio
import random

import httpx
import pytest
from tests.gateway.browser.conftest import Stand, until
from tests.gateway.browser.fleet import FIRST, MINUTE, SECOND, Fleet, fleet

from web_router.mcp.browsers import BrowserSessions
from web_router_gateway.browser import constants
from web_router_gateway.browser.session import Session
from web_router_gateway.execution import ExecutionCode, ExecutionError

__all__ = ["fleet"]


@pytest.fixture(autouse=True)
def fixed_order(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(random, "sample", lambda addresses, _count: list(addresses))
    monkeypatch.setattr(constants, "WORKER_OPEN_SECONDS", 0.1)
    monkeypatch.setattr(constants, "WORKER_CLOSE_SECONDS", 0.3)


def stick(fleet: Fleet, *stuck: str) -> None:
    """Have the workers at ``stuck`` never answer. The others are free."""

    async def answering(request: httpx.Request) -> httpx.Response:
        if request.url.host in stuck:
            await asyncio.Event().wait()
        return httpx.Response(201 if request.method == "POST" else 204)

    fleet.answering = answering


async def test_a_stuck_worker_does_not_hide_a_free_one(stand: Stand, fleet: Fleet) -> None:
    stick(fleet, FIRST)  # for longer than an open looks for a worker
    _, open_session = stand.browsers(browser=fleet.section())
    session = await open_session()
    assert fleet.asked == [("POST", FIRST), ("DELETE", FIRST), ("POST", SECOND)]
    await session.close()


async def test_an_open_that_only_stuck_workers_got_ends_at_the_librarys_limit_free_of_charge(
    stand: Stand, fleet: Fleet, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    assert BrowserSessions.open.__kwdefaults__ is not None
    monkeypatch.setitem(BrowserSessions.open.__kwdefaults__, "timeout", 1.0)
    stick(fleet, FIRST, SECOND)
    _, open_session = stand.browsers(browser=fleet.section())
    opening = asyncio.create_task(open_session())
    await until(lambda: ("DELETE", FIRST) in fleet.asked)
    monkeypatch.setattr(constants, "WORKER_OPEN_SECONDS", 60)  # so the limit comes while the second is asked
    with pytest.raises(ExecutionError) as caught:
        await opening
    assert caught.value.code is ExecutionCode.GATEWAY_BUSY
    assert f"{FIRST} did not answer (TimeoutError: ); {SECOND} had not answered yet" in caplog.text
    await until(lambda: stand.holds() == [("settled", 0)])
    await until(lambda: ("DELETE", SECOND) in fleet.asked)  # a browser that starts after all is closed


async def test_a_worker_whose_session_opened_but_cannot_be_used_is_still_paid(
    stand: Stand, fleet: Fleet, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unusable(*_: object) -> None:
        raise RuntimeError("no policy")

    monkeypatch.setattr(Session, "_policy", unusable)
    _, open_session = stand.browsers(browser=fleet.section())
    with pytest.raises(ExecutionError) as caught:
        await open_session()
    assert caught.value.code is ExecutionCode.VENDOR_ERROR
    assert stand.holds() == [("settled", MINUTE)]
