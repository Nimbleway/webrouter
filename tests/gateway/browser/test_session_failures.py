"""What a failed open, a failed release or a store that is away does to a session, its hold and its charge."""

from __future__ import annotations

import asyncio

import httpx
import pytest
from sqlalchemy.exc import OperationalError
from tests.gateway.browser.conftest import FULL_MICROS, MINUTE_MICROS, SECRET, Stand, ended

from web_router.exceptions import ConfigurationError
from web_router.mcp.browsers import BrowserSessions
from web_router_gateway.api import ApiError
from web_router_gateway.browser import Session
from web_router_gateway.browser import meter as meter_module
from web_router_gateway.browser import table as table_module
from web_router_gateway.execution import ExecutionCode, ExecutionError


async def test_a_release_the_vendor_does_not_confirm_is_logged_and_charged_the_whole_hold(
    stand: Stand, caplog: pytest.LogCaptureFixture
) -> None:
    _, open_session = stand.browsers()
    session = await open_session()
    stand.steel.release_status = 500
    await session.close()
    assert stand.holds() == [("settled", FULL_MICROS)]
    assert "steel did not confirm the end" in caplog.text
    assert "ending a browser session failed: ProviderError" in caplog.text


async def test_a_caller_that_gives_up_on_the_close_leaves_it_to_finish(stand: Stand) -> None:
    _, open_session = stand.browsers()
    session = await open_session()
    stand.steel.gate = asyncio.Event()
    closing = asyncio.create_task(session.close())
    async with asyncio.timeout(5):
        while not stand.steel.releases:
            await asyncio.sleep(0.01)
    closing.cancel()
    with pytest.raises(asyncio.CancelledError):
        await closing
    stand.steel.gate.set()
    await ended(session)
    assert not stand.steel.running
    assert stand.holds() == [("settled", MINUTE_MICROS)]


async def test_a_release_that_failed_once_is_asked_for_again(stand: Stand, monkeypatch: pytest.MonkeyPatch) -> None:
    close_all = BrowserSessions.aclose

    async def failing_once(pages: BrowserSessions) -> None:
        stand.steel.release_status = 500
        await close_all(pages)
        stand.steel.release_status = 200

    monkeypatch.setattr(BrowserSessions, "aclose", failing_once)
    _, open_session = stand.browsers()
    await (await open_session()).close()
    assert not stand.steel.running
    assert stand.holds() == [("settled", MINUTE_MICROS)]


@pytest.mark.parametrize(
    ("status", "error", "charged"),
    [
        (401, None, 0),
        (404, None, 0),
        (200, httpx.ConnectError, 0),
        (500, None, FULL_MICROS),
        (200, httpx.ReadTimeout, FULL_MICROS),
    ],
)
async def test_a_failed_open_is_charged_unless_no_session_can_have_started(
    stand: Stand,
    caplog: pytest.LogCaptureFixture,
    status: int,
    error: type[httpx.TransportError] | None,
    charged: int,
) -> None:
    _, open_session = stand.browsers()
    stand.steel.open_status, stand.steel.open_error = status, error
    with pytest.raises(ExecutionError) as caught:
        await open_session()
    assert caught.value.code is ExecutionCode.PROVIDER_ERROR
    assert ("the full price of one is charged" in caught.value.message) is (charged == FULL_MICROS)
    assert SECRET not in str(caught.value) + caught.value.message + caplog.text
    assert "did not confirm" not in caplog.text  # there is no session whose end it could confirm
    assert caught.value.__cause__ is None  # a logged traceback would show the vendor's error, and its text
    assert caught.value.__suppress_context__
    assert stand.holds() == [("settled", charged)]
    assert [(event.outcome, event.selected_backend) for event in stand.events()] == [("failed", None)]
    stand.steel.open_status, stand.steel.open_error = 200, None
    await (await open_session()).close()  # the key's place is free again


@pytest.mark.parametrize(("release_status", "charged"), [(200, MINUTE_MICROS), (500, FULL_MICROS)])
async def test_a_failure_after_the_vendor_opened_a_session_is_charged_as_any_session(
    stand: Stand, monkeypatch: pytest.MonkeyPatch, release_status: int, charged: int
) -> None:
    def unusable(*_: object) -> None:
        raise ConfigurationError("a bad setting")

    monkeypatch.setattr(Session, "_policy", unusable)
    stand.steel.release_status = release_status
    _, open_session = stand.browsers()
    with pytest.raises(ExecutionError) as caught:
        await open_session()
    assert "charged as any session" in caught.value.message
    assert len(stand.steel.opens) == 1 and bool(stand.steel.running) is (release_status == 500)
    assert stand.holds() == [("settled", charged)]


async def test_a_cancelled_open_leaves_no_session(stand: Stand) -> None:
    table, open_session = stand.browsers()
    stand.steel.gate = asyncio.Event()
    opening = asyncio.create_task(open_session())
    async with asyncio.timeout(5):
        while not stand.steel.opens:
            await asyncio.sleep(0.01)
    opening.cancel()
    with pytest.raises(asyncio.CancelledError):
        await opening
    (session,) = table._sessions.values()
    with pytest.raises(ApiError, match="still opening or ending"):
        await open_session()
    stand.steel.gate.set()
    await ended(session)
    assert not stand.steel.running
    assert stand.holds() == [("settled", MINUTE_MICROS)]


async def test_a_stop_does_not_wait_for_a_vendor_that_hangs(
    stand: Stand, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(table_module, "STOP_SECONDS", 0.05)
    table, open_session = stand.browsers()
    stand.steel.gate = asyncio.Event()
    opening = asyncio.create_task(open_session())
    async with asyncio.timeout(5):
        while not stand.steel.opens:
            await asyncio.sleep(0.01)
    await asyncio.wait_for(table.aclose(), 5)
    assert not opening.done() and "1 browser sessions unsettled" in caplog.text
    stand.steel.gate.set()
    await ended(await opening)


async def test_a_store_that_cannot_settle_leaves_the_hold_and_the_vendors_refusal_as_the_answer(
    stand: Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    def away(*_: object, **__: object) -> None:
        raise OperationalError("settle", {}, Exception("store away"))

    monkeypatch.setattr(meter_module, "settle", away)
    _, open_session = stand.browsers()
    stand.steel.open_status = 401
    with pytest.raises(ExecutionError) as caught:
        await open_session()
    assert caught.value.code is ExecutionCode.PROVIDER_ERROR
    assert "charged" not in caught.value.message  # the full hold is, once orphan recovery runs
    assert stand.holds() == [("held", None)]
