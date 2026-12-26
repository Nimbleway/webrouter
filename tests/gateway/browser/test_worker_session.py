"""What a worker's answers, late answers and certificates mean to the session on it."""

from __future__ import annotations

import asyncio
import gzip
import ssl
from pathlib import Path

import httpx
import pytest
from cryptography.x509.oid import ExtendedKeyUsageOID
from tests.gateway.browser.conftest import Client, Stand, opened
from tests.gateway.browser.fleet import FIRST, MINUTE, Fleet, fleet, gateway_certificates, until
from tests.gateway.browser_worker.conftest import Worker, write_certificates
from tests.gateway.browser_worker.test_start import listening
from tests.gateway.mcp.conftest import call

from web_router.exceptions import (
    BrowserActionError,
    BrowserActionTimeoutError,
    ElementNotFoundError,
    NavigationError,
    PageClosedError,
    StaleElementError,
    WebRouterError,
)
from web_router_gateway.browser import constants, worker_session
from web_router_gateway.browser.worker_session import NotTaken, WorkerSession
from web_router_gateway.browser.workers import WorkerPool
from web_router_gateway.config.schema_browser import Workers
from web_router_gateway.errors import GatewayConfigError
from web_router_gateway.execution import ExecutionError

__all__ = ["fleet"]

URL = "https://example.com/"
PRIVATE = "http://127.0.0.1/"
PAGE = b'{"url": "https://example.com/", "title": "", "content": "", "format": "text"}'


@pytest.fixture
async def session(fleet: Fleet) -> WorkerSession:
    session = WorkerSession(FIRST, ssl.create_default_context(), lambda: 0.0)
    await session.open()
    return session


@pytest.mark.parametrize(
    "kind", [BrowserActionError, BrowserActionTimeoutError, ElementNotFoundError, NavigationError, StaleElementError]
)
async def test_a_failed_action_fails_here_as_it_did_there(
    fleet: Fleet, session: WorkerSession, kind: type[BrowserActionError]
) -> None:
    fleet.one.handle.raises = kind("local", "inner", "click", "no luck")
    with pytest.raises(kind, match="no luck") as caught:
        await session.click(ref="e1")
    assert type(caught.value) is kind and caught.value.session_id == session.session_id


async def test_an_address_the_worker_refuses_is_refused_without_ending_the_session(session: WorkerSession) -> None:
    with pytest.raises(WebRouterError, match="browser_goto refused: that is a private or loopback") as caught:
        await session.goto(PRIVATE)
    assert not isinstance(caught.value, BrowserActionError)
    assert (await session.press("Enter")).title == "press"


async def test_arguments_the_worker_refuses_are_the_callers_to_fix(session: WorkerSession) -> None:
    with pytest.raises(ValueError, match="timeout"):
        await session.goto(URL, timeout=-1000)


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(200, text="<html>"),
        httpx.Response(500, text="oops"),
        httpx.Response(500, text="[" * 200_000),
        httpx.Response(200, content=gzip.compress(PAGE), headers={"content-encoding": "gzip"}),
        httpx.Response(422, json={"error": {"type": "Unheard", "detail": "?"}}),
        httpx.Response(404, json=[]),
    ],
)
async def test_an_answer_no_worker_gives_means_the_session_is_lost(
    fleet: Fleet, session: WorkerSession, answer: httpx.Response
) -> None:
    async def answering(_request: httpx.Request) -> httpx.Response:
        return answer

    fleet.answering = answering
    with pytest.raises(PageClosedError, match="stopped answering"):
        await session.read()


async def test_an_action_gets_its_own_time_and_what_the_worker_may_add(
    fleet: Fleet, session: WorkerSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(constants, "WORKER_GRACE_SECONDS", 0.1)
    waited: list[float] = []

    async def answering(_request: httpx.Request) -> httpx.Response:
        began = asyncio.get_running_loop().time()
        try:
            await asyncio.sleep(5)
        finally:
            waited.append(asyncio.get_running_loop().time() - began)
        raise AssertionError("it was waited for too long")

    fleet.answering = answering
    with pytest.raises(PageClosedError):
        await session.click(ref="e1", timeout=0.2)
    with pytest.raises(PageClosedError):
        await session.type("hi", ref="e1", submit=True, timeout=0.2)
    assert waited == [pytest.approx(0.3, abs=0.09), pytest.approx(0.5, abs=0.09)]


async def test_a_huge_answer_is_dropped_and_the_session_goes_on(
    fleet: Fleet, session: WorkerSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(constants, "MAX_WORKER_ANSWER", 20)
    with pytest.raises(BrowserActionError, match="too large") as caught:
        await session.read()
    assert type(caught.value) is BrowserActionError
    monkeypatch.undo()
    assert (await session.press("Enter")).title == "press"


async def test_a_page_action_on_a_lost_worker_ends_the_session(gateway: Client, stand: Stand, fleet: Fleet) -> None:
    async with gateway(browser=fleet.section()) as client:
        session = {"session_id": await opened(client)}
        fleet.workers.clear()
        lost = await call(client, "browser_goto", {**session, "url": URL})
        assert lost["isError"] and "stopped answering" in lost["content"][0]["text"]
        assert FIRST not in str(lost)
        early = await call(client, "browser_open", {})  # told to open another, it need not close the lost one first
        assert "still opening or ending" in early["content"][0]["text"]
        await until(lambda: stand.holds() == [("settled", MINUTE)])
        fleet.workers[FIRST] = Worker()
        await opened(client)


async def test_a_worker_that_answers_too_late_is_told_to_close(
    stand: Stand, fleet: Fleet, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(constants, "WORKER_OPEN_SECONDS", 0.05)

    async def answering(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            await asyncio.sleep(5)
        return httpx.Response(204)

    fleet.answering = answering
    _, open_session = stand.browsers(browser=fleet.section())
    with pytest.raises(ExecutionError):
        await open_session()
    methods = [method for method, _ in fleet.asked]
    assert methods.count("DELETE") == methods.count("POST") > 0
    assert stand.holds() == [("settled", 0)]


async def test_an_open_that_is_given_up_ends_the_session_it_started(fleet: Fleet) -> None:
    gate = asyncio.Event()
    fleet.one.opening = gate.wait
    session = WorkerSession(FIRST, ssl.create_default_context(), lambda: 0.0)
    opening = asyncio.create_task(session.open())
    await until(lambda: fleet.one.opened)
    opening.cancel()
    gate.set()
    with pytest.raises(asyncio.CancelledError):
        await opening
    assert session.released and fleet.one.finished.is_set()


async def test_only_the_worker_the_address_names_is_trusted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    own, worker = gateway_certificates(tmp_path), Worker()
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")  # which leads nowhere
    write_certificates(tmp_path / "stranger", ExtendedKeyUsageOID.SERVER_AUTH)
    pool = WorkerPool(Workers(addresses=("localhost",), certificates=str(own), minute_usd=0.001))
    for folder, trusted in (("stranger", False), ("worker", True)):
        async with listening(worker, tmp_path / folder) as url:
            monkeypatch.setattr(worker_session, "WORKER_PORT", int(url.rsplit(":", 1)[1]))
            session = WorkerSession("localhost", pool._tls, lambda: 0.0)
            if not trusted:
                with pytest.raises(NotTaken, match="certificate"):
                    await session.open()
                assert not worker.opened
                continue
            await session.open()
            assert (await session.goto(URL)).title == "goto"
            await session.release()
            assert worker.handle.released == 1


@pytest.mark.parametrize("file", ["ca.crt", "tls.crt", "tls.key"])
def test_certificates_that_cannot_be_used_stop_the_start(tmp_path: Path, file: str) -> None:
    own = gateway_certificates(tmp_path)
    for spoil in ((own / file).unlink, lambda: (own / file).write_text("no certificate")):
        spoil()
        with pytest.raises(GatewayConfigError, match=str(own)):
            WorkerPool(Workers(addresses=("localhost",), certificates=str(own), minute_usd=0.001))
