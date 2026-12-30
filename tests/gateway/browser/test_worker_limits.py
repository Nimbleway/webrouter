"""What the Gateway bounds when it asks a worker: time, connections, and what a worker's own words may do."""

from __future__ import annotations

import asyncio
import ssl
from collections.abc import AsyncIterator

import httpx
import pytest
import uvicorn
from tests.gateway.browser.conftest import MINUTE_MICROS, Stand, until
from tests.gateway.browser.fleet import FIRST, MINUTE_USD, SECOND, Fleet, fleet
from tests.gateway.execution.conftest import TEAM

from web_router.exceptions import BrowserActionError, PageClosedError
from web_router_gateway.browser import constants, worker_session
from web_router_gateway.browser.worker_session import NotTaken, WorkerSession
from web_router_gateway.browser.workers import WorkerPool
from web_router_gateway.config.schema_browser import Workers
from web_router_gateway.execution import ExecutionCode, ExecutionError

__all__ = ["fleet"]

PAGE = {"url": "https://example.com/", "title": ""}


def session_on(address: str) -> WorkerSession:
    return WorkerSession(address, ssl.create_default_context(), lambda: 0.0)


def pool_of(fleet: Fleet) -> WorkerPool:
    return WorkerPool(Workers.model_validate(fleet.section()["workers"]))


async def test_only_an_open_and_a_close_give_up_on_a_slow_connection(fleet: Fleet) -> None:
    limits: list[float | None] = []

    async def answering(request: httpx.Request) -> httpx.Response:
        limits.append(request.extensions["timeout"]["connect"])
        return httpx.Response(200 if request.url.path.endswith("/press") else 201, json=PAGE)

    fleet.answering = answering
    session = session_on(FIRST)
    await session.open()
    await session.press("Enter")
    await session.release()
    assert limits == [constants.WORKER_CONNECT_SECONDS, None, constants.WORKER_CONNECT_SECONDS]


async def test_no_action_uses_a_connection_the_worker_is_about_to_close() -> None:
    async with worker_session._client(ssl.create_default_context()) as client:
        transport = client._transport
        assert isinstance(transport, httpx.AsyncHTTPTransport)
        kept = transport._pool._keepalive_expiry
    assert kept is not None and kept < uvicorn.Config("app").timeout_keep_alive


async def test_an_address_no_url_can_hold_is_passed_over(fleet: Fleet, caplog: pytest.LogCaptureFixture) -> None:
    session = session_on("10.0.0.300")
    with pytest.raises(NotTaken, match=r"InvalidURL: .*10\.0\.0\.300"):
        await session.open()
    assert session.released and not caplog.records


async def test_an_open_that_is_given_up_ends_the_session_it_started(fleet: Fleet) -> None:
    gate = asyncio.Event()
    fleet.one.opening = gate.wait
    session = session_on(FIRST)
    opening = asyncio.create_task(session.open())
    await until(lambda: fleet.one.opened)
    opening.cancel()
    gate.set()
    with pytest.raises(asyncio.CancelledError):
        await opening
    assert session.released and fleet.one.finished.is_set()


async def test_a_session_that_may_still_run_after_a_failed_open_is_logged(
    fleet: Fleet, caplog: pytest.LogCaptureFixture
) -> None:
    async def answering(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadError("it went away")

    fleet.answering = answering
    with pytest.raises(NotTaken):
        await session_on(FIRST).open()
    assert f"{FIRST} did not confirm a session's end: ReadError" in caplog.text


async def test_a_refusal_cannot_flood_an_answer_or_forge_a_log_line(
    fleet: Fleet, caplog: pytest.LogCaptureFixture
) -> None:
    session = session_on(FIRST)
    await session.open()

    async def answering(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json={"error": {"type": "BrowserActionError", "detail": "no\n" * 100_000}})

    fleet.answering = answering
    with pytest.raises(BrowserActionError) as caught:
        await session.click(ref="e1")
    assert len(str(caught.value)) < 1000
    with pytest.raises(ExecutionError):
        await pool_of(fleet).open(asyncio.Event())
    assert "no\\nno" in caplog.messages[-1] and "\n" not in caplog.messages[-1]


async def test_what_a_worker_that_speaks_no_http_said_is_cut_short(fleet: Fleet) -> None:
    async def answering(_request: httpx.Request) -> httpx.Response:
        raise httpx.RemoteProtocolError("spam" * 50_000)

    fleet.answering = answering
    with pytest.raises(NotTaken, match="RemoteProtocolError: spam") as caught:
        await session_on(FIRST).open()
    assert len(str(caught.value)) < 1000


async def test_an_error_too_long_to_be_one_is_not_read(fleet: Fleet, monkeypatch: pytest.MonkeyPatch) -> None:
    session = session_on(FIRST)
    await session.open()
    parts = iter([b'{"error": {"type": "BrowserActionError", "detail": "no"}}', b" ", b" "])

    async def error() -> AsyncIterator[bytes]:
        for part in parts:
            yield part

    async def answering(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(422, content=error())

    fleet.answering = answering
    monkeypatch.setattr(constants, "MAX_WORKER_ERROR_ANSWER", 20)
    with pytest.raises(PageClosedError):
        await session.press("Enter")
    assert len(list(parts)) == 2


async def test_a_session_is_closed_once_even_when_its_closer_gives_up(
    fleet: Fleet, caplog: pytest.LogCaptureFixture
) -> None:
    session = session_on(FIRST)
    await session.open()
    gate = asyncio.Event()

    async def answering(_request: httpx.Request) -> httpx.Response:
        await gate.wait()
        raise httpx.ReadError("it went away")

    fleet.answering = answering
    first, second = asyncio.create_task(session.release()), asyncio.create_task(session.release())
    await until(lambda: ("DELETE", FIRST) in fleet.asked)
    first.cancel()
    await asyncio.wait([first])
    assert not session.released and not second.done()
    gate.set()
    await second
    assert session.released and fleet.asked.count(("DELETE", FIRST)) == 1
    assert "did not confirm a session's end: ReadError" in caplog.text


async def test_the_workers_are_asked_in_no_fixed_order(fleet: Fleet, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(constants, "WORKER_WAIT_SECONDS", 0)
    fleet.workers.clear()
    first: set[str] = set()
    for _ in range(40):
        fleet.asked.clear()
        with pytest.raises(ExecutionError):
            await pool_of(fleet).open(asyncio.Event())
        first.add(fleet.asked[0][1])
    assert first == {FIRST, SECOND}


async def test_a_stop_asks_no_further_worker(fleet: Fleet, caplog: pytest.LogCaptureFixture) -> None:
    ending = asyncio.Event()

    async def answering(_request: httpx.Request) -> httpx.Response:
        ending.set()
        return httpx.Response(409, json={})

    fleet.answering = answering
    with pytest.raises(ExecutionError):
        await pool_of(fleet).open(ending)
    assert len(fleet.asked) == 1 and not caplog.messages, "no worker is to blame"


async def test_a_vendor_listed_before_the_workers_keeps_its_own_price(stand: Stand, fleet: Fleet) -> None:
    _, open_session = stand.browsers(browser=fleet.section(vendors=["steel", "workers"]))
    await (await open_session()).close()
    assert stand.holds() == [("settled", MINUTE_MICROS)]
    assert not fleet.asked


async def test_a_spent_budget_refuses_the_open_before_a_worker_is_asked(stand: Stand, fleet: Fleet) -> None:
    team = {"id": TEAM, "budgets": [{"limit_usd": 10 * MINUTE_USD, "period": "day"}]}  # one longest session
    _, open_session = stand.browsers(browser=fleet.section(), teams=[team])
    await (await open_session()).close()
    fleet.asked.clear()
    with pytest.raises(ExecutionError) as caught:
        await open_session()
    assert (caught.value.code, fleet.asked) == (ExecutionCode.BUDGET_EXCEEDED, [])
