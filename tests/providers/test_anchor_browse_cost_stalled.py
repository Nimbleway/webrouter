"""A read of an ended session that never ends: the finished answer waits for it no longer than the base class allows.

The sync tests call a host on this machine that answers the read a byte at a
time. httpx limits each wait on a socket and not their sum, so no timeout of
the request ends such a read: only a limit on the whole of it does. The async
read is cancelled by the clock, which a scripted transport shows as well.

How long an answer waits is the base class's to say, and
``tests/test_deadline_optional.py`` has the tests of that. These show that
Anchor's read goes through it on both paths, and what becomes of the thread
and the client a sync read runs on.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from tests.providers._anchor_browse import (  # noqa: F401  (fixtures)
    ANSWERED,
    END_SESSION,
    POLL_CALL,
    READ_SESSION,
    START_CALL,
    STARTED,
    TASK,
    Anchor,
    key,
    no_waiting,
    provider_on,
)
from web_router.providers import _deadline, _total_limit
from web_router.providers.anchor_browse import AnchorBrowseProvider
from web_router.types import BrowseRequest

pytestmark = pytest.mark.usefixtures("no_waiting", "key")

ANSWER = ("Example Domain", None, None)
"""The task's answer, its cost and the cost's source, when the session could not be read."""

BYTE_GAP = 0.02
"""Seconds between the bytes of a slow reply: never long without one, so no timeout of the request runs out."""

SHORT_WAIT, CALLERS_WAIT, SLACK = 0.5, 1.5, 1.5
"""Seconds. The base class's five, shortened. A caller's wait, long enough that the read is still made after the
task's other calls on a slow machine. And how much later than either an answer may come back here."""


class Host:
    """An Anchor on this machine: it answers a task's calls, and the read of the task's session a byte at a time."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.closing = threading.Event()
        self.url = ""


@pytest.fixture
def host() -> Iterator[Host]:
    served = Host()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        """Keeps the connection open between calls, as Anchor does, so the read is not a new connection."""

        def answer(self) -> None:
            call = (self.command, self.path)
            served.calls.append(call)
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            if call == READ_SESSION:
                self.answer_slowly()
                return
            body = json.dumps(STARTED if self.command == "POST" else ANSWERED).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_POST = do_DELETE = answer

        def answer_slowly(self) -> None:
            """A header that never ends, until the test does or the client hangs up."""
            self.close_connection = True
            try:
                self.wfile.write(b"HTTP/1.1 200 OK\r\nX-Slow: ")
                while not served.closing.wait(BYTE_GAP):
                    self.wfile.write(b"x")
            except OSError:
                pass

        def log_message(self, format: str, *args: object) -> None:
            """Nothing: the default writes each request to stderr."""

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    served.url = f"http://127.0.0.1:{server.server_port}"
    yield served
    served.closing.set()
    server.shutdown()
    server.server_close()


def _browse(host: Host, timeout: float) -> tuple[float, tuple[str | None, float | None, str | None]]:
    """How long a sync browse of ``host`` took, and what it answered."""
    provider = AnchorBrowseProvider(base_url=host.url)
    started = time.monotonic()
    try:
        response = provider.browse(BrowseRequest(task=TASK), timeout=timeout)
    finally:
        provider.close()
    return time.monotonic() - started, (response.answer, response.cost_usd, response.cost_source)


def test_a_sync_read_that_never_ends_holds_an_answer_for_the_optional_wait_not_the_callers(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    """This caller gave the task ten minutes, and is not kept that long for its cost."""
    monkeypatch.setattr(_deadline, "OPTIONAL_CALL_WAIT", SHORT_WAIT)
    before = set(threading.enumerate())

    took, answered = _browse(host, timeout=600)

    assert took < SHORT_WAIT + SLACK
    assert host.calls == [START_CALL, POLL_CALL, END_SESSION, READ_SESSION]
    assert answered == ANSWER
    assert all(thread.daemon for thread in set(threading.enumerate()) - before), "the read left behind holds up no exit"


def test_a_sync_read_that_never_ends_does_not_hold_an_answer_past_its_callers_wait(host: Host) -> None:
    took, answered = _browse(host, timeout=CALLERS_WAIT)

    assert took < CALLERS_WAIT + SLACK
    assert host.calls == [START_CALL, POLL_CALL, END_SESSION, READ_SESSION]
    assert answered == ANSWER


def test_a_read_left_behind_holds_up_no_later_task(host: Host, monkeypatch: pytest.MonkeyPatch) -> None:
    """The read is sent on a client of its own, so the connection it keeps is none a task's own calls wait for.

    One connection to a pool makes that plain. The first task's read is still going when the second task starts,
    on a reply that never ends. The second task is answered all the same; its own read finds the other pool
    taken, and so its answer too goes without a cost.
    """
    monkeypatch.setattr(_deadline, "OPTIONAL_CALL_WAIT", SHORT_WAIT)
    provider = AnchorBrowseProvider(base_url=host.url, limits=httpx.Limits(max_connections=1))
    started = time.monotonic()
    try:
        answered = [provider.browse(BrowseRequest(task=TASK), timeout=30) for _ in range(2)]
    finally:
        provider.close()

    assert time.monotonic() - started < 2 * SHORT_WAIT + SLACK
    assert [(response.answer, response.cost_usd, response.cost_source) for response in answered] == [ANSWER, ANSWER]
    assert host.calls == [START_CALL, POLL_CALL, END_SESSION, READ_SESSION, START_CALL, POLL_CALL, END_SESSION]


class _StalledRead(Anchor):
    """An Anchor whose answer to the session read never comes."""

    async def __call__(self, request: httpx.Request) -> httpx.Response:  # type: ignore[override]
        if (request.method, request.url.raw_path.decode()) == READ_SESSION:
            self.calls.append(READ_SESSION)
            await asyncio.Event().wait()
        return super().__call__(request)


async def test_an_async_read_that_never_ends_holds_an_answer_for_the_optional_wait_not_the_callers(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A request's timeout bounds each wait on the socket, not the whole reply, so the clock cancels the read."""
    monkeypatch.setattr(_deadline, "OPTIONAL_CALL_WAIT", SHORT_WAIT)
    api = _StalledRead()
    started = time.monotonic()

    with caplog.at_level(logging.DEBUG, logger="web_router.providers.anchor_browse"):
        response = await provider_on(api).abrowse(BrowseRequest(task=TASK), timeout=600)

    assert time.monotonic() - started < SHORT_WAIT + SLACK
    assert api.calls == [START_CALL, POLL_CALL, END_SESSION, READ_SESSION]
    assert (response.answer, response.cost_usd, response.cost_source) == ANSWER
    assert "(TimeoutError)" in caplog.text


async def test_an_async_read_that_never_ends_does_not_hold_an_answer_past_its_callers_wait() -> None:
    api = _StalledRead()
    started = time.monotonic()

    response = await provider_on(api).abrowse(BrowseRequest(task=TASK), timeout=CALLERS_WAIT)

    assert time.monotonic() - started < CALLERS_WAIT + SLACK
    assert api.calls == [START_CALL, POLL_CALL, END_SESSION, READ_SESSION]
    assert (response.answer, response.cost_usd, response.cost_source) == ANSWER


# -- The thread and the client a sync read runs on ------------------------------


def test_a_read_no_thread_can_be_started_for_does_not_lose_the_answer(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The sync read runs in a thread of its own, and a process at its limit of threads cannot start one."""

    class NoThread:
        def __init__(self, **_: Any) -> None:
            pass

        def start(self) -> None:
            raise RuntimeError("can't start new thread")

    monkeypatch.setattr(_total_limit, "threading", SimpleNamespace(Thread=NoThread))
    api = Anchor()

    with caplog.at_level(logging.DEBUG, logger="web_router.providers.anchor_browse"):
        response = provider_on(api).browse(BrowseRequest(task=TASK))

    assert api.calls == [START_CALL, POLL_CALL, END_SESSION]
    assert (response.answer, response.cost_usd, response.cost_source) == ("Example Domain", None, None)
    assert "(RuntimeError)" in caplog.text


def test_the_client_for_optional_calls_is_a_second_one_built_on_first_use_and_shut_with_the_provider() -> None:
    """A second client, so that a read left behind keeps no connection a task's own calls wait for."""
    provider = AnchorBrowseProvider()
    provider.close()
    assert provider._sync is None and provider._optional_sync is None, "closing builds no client"

    tasks, reads = provider._client, provider._optional_client
    assert reads is not tasks and provider._optional_client is reads

    provider.close()
    assert tasks.is_closed and reads.is_closed


class _Counted(httpx.MockTransport):
    """A transport of the caller's that counts how often it is closed."""

    closed = 0

    def close(self) -> None:
        self.closed += 1


def test_on_a_transport_of_the_callers_there_is_one_client_and_the_transport_is_closed_once() -> None:
    """The caller's transport is one pool whichever client sends through it, so a second would only close it again."""
    transport = _Counted(Anchor())
    provider = AnchorBrowseProvider(transport=transport)

    response = provider.browse(BrowseRequest(task=TASK))
    assert response.cost_source == "reported"
    assert provider._optional_client is provider._client and provider._optional_sync is None

    provider.close()
    assert transport.closed == 1


def test_a_transport_the_caller_mounted_is_the_callers_too() -> None:
    """Nothing is sent here: which transport serves a request depends on the machine's proxy settings as well."""
    transport = _Counted(Anchor())
    provider = AnchorBrowseProvider(mounts={"https://": transport})

    assert provider._optional_client is provider._client and provider._optional_sync is None

    provider.close()
    assert transport.closed == 1


@pytest.mark.parametrize("mounts", [{}, {"all://": None}], ids=["empty", "a-pattern-with-no-transport"])
def test_mounts_that_hold_no_transport_leave_the_second_client_in_place(mounts: dict[str, None]) -> None:
    """They hand httpx no transport, so requests still go through each client's own pool."""
    provider = AnchorBrowseProvider(mounts=mounts)
    try:
        assert provider._optional_client is not provider._client
    finally:
        provider.close()


CANNOT_BE_BUILT: dict[str, Exception] = {
    "a-certificate-file-that-cannot-be-read": PermissionError(13, "Permission denied"),
    "a-proxy-httpx-cannot-use": httpx.InvalidURL("Invalid port"),
    "a-package-that-is-missing": ImportError("socksio"),
}
"""What building a client may raise that sending a request does not."""


@pytest.mark.parametrize("failure", CANNOT_BE_BUILT.values(), ids=CANNOT_BE_BUILT.keys())
def test_a_second_client_that_cannot_be_built_does_not_lose_the_answer(
    failure: Exception, host: Host, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The task's own client was built as the task started. The one for the read is built once the task is over,
    and what it takes to build, a certificate file for one, may be gone by then."""
    provider = AnchorBrowseProvider(base_url=host.url)
    build = provider._new_sync_client
    built: list[httpx.Client] = []

    def once() -> httpx.Client:
        if built:
            raise failure
        built.append(build())
        return built[0]

    monkeypatch.setattr(provider, "_new_sync_client", once)
    try:
        with caplog.at_level(logging.DEBUG, logger="web_router.providers.anchor_browse"):
            response = provider.browse(BrowseRequest(task=TASK), timeout=30)
    finally:
        provider.close()

    assert host.calls == [START_CALL, POLL_CALL, END_SESSION]
    assert (response.answer, response.cost_usd, response.cost_source) == ANSWER
    assert f"({type(failure).__name__})" in caplog.text


async def test_an_async_read_builds_no_client_for_optional_calls() -> None:
    """An async call that is late is cancelled, and gives its connection back: it needs no pool of its own."""
    provider = provider_on(Anchor())

    response = await provider.abrowse(BrowseRequest(task=TASK))
    await provider.aclose()

    assert response.cost_source == "reported"
    assert provider._sync is None and provider._optional_sync is None


def test_the_client_of_a_read_left_behind_is_one_that_close_shuts(host: Host, monkeypatch: pytest.MonkeyPatch) -> None:
    """The read's client is built before the read is handed to its thread.

    Built in there, it could come after a ``close()`` that then never shut it. Here the thread gets to run only
    once the provider is closed, and its caller's wait for it is over at once.
    """
    held_back: list[Callable[[], None]] = []

    class Later:
        def __init__(self, *, target: Callable[..., None], args: tuple[Any, ...], daemon: bool) -> None:
            self.run = lambda: target(*args)

        def start(self) -> None:
            held_back.append(self.run)

    monkeypatch.setattr(_total_limit, "threading", SimpleNamespace(Thread=Later))
    monkeypatch.setattr(_total_limit, "wait", lambda calls, _: (set(), set(calls)))
    provider = AnchorBrowseProvider(base_url=host.url)

    response = provider.browse(BrowseRequest(task=TASK), timeout=30)
    client = provider._optional_sync
    provider.close()
    for run in held_back:
        run()

    assert (response.answer, response.cost_usd, response.cost_source) == ANSWER
    assert client is not None and client.is_closed, "built before the read was handed over, so close() found it"
    assert provider._optional_sync is client, "and the read left behind built no other"
    assert host.calls == [START_CALL, POLL_CALL, END_SESSION], "the read never went out: its client was shut first"
