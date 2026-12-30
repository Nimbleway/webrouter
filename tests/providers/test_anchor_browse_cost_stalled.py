"""A read of an ended session that never ends: the finished answer waits for it no longer than the base class allows.

The sync tests call a host on this machine that answers the read a byte at a
time. httpx limits each wait on a socket and not their sum, so no timeout of
the request ends such a read: only a limit on the whole of it does. The async
read is cancelled by the clock, which a scripted transport shows as well.

How long an answer waits is the base class's to say, and
``tests/test_deadline_optional.py`` has the tests of that. These show that
Anchor's read goes through it on both paths.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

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
from web_router.providers import _deadline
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
