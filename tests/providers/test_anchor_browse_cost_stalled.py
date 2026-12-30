"""A read of an ended session that stalls: the finished answer is not held for it past the time the read is given.

The sync tests call a host on this machine. Only a real socket waits out a
request's timeout, and nothing cancels a sync request, so the timeout each of
its waits is given is all that bounds it. The async read is cancelled by the
clock, which a scripted transport shows as well.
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
from web_router.providers import anchor_browse
from web_router.providers.anchor_browse import AnchorBrowseProvider
from web_router.types import BrowseRequest

pytestmark = pytest.mark.usefixtures("no_waiting", "key")

ANSWER = ("Example Domain", None, None)
"""The task's answer, its cost and the cost's source, when the session could not be read."""


class Host:
    """An Anchor on this machine: it answers a task's calls, and never the read of the task's session."""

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
                served.closing.wait()
                return
            body = json.dumps(STARTED if self.command == "POST" else ANSWERED).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_POST = do_DELETE = answer

        def log_message(self, format: str, *args: object) -> None:
            """Nothing: the default writes each request to stderr."""

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    served.url = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        yield served
    finally:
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


def test_a_sync_read_that_stalls_holds_an_answer_for_the_reads_own_wait_not_the_callers(
    host: Host, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Five seconds, shortened here. A request of this client may wait two minutes, and this caller gave ten."""
    monkeypatch.setattr(anchor_browse, "ANCHOR_SESSION_READ_WAIT", 1.0)

    with caplog.at_level(logging.DEBUG, logger="web_router.providers.anchor_browse"):
        took, answered = _browse(host, timeout=600)

    assert took < 3, "given up after half a second: half of the read's one, for the wait on the session's answer"
    assert host.calls == [START_CALL, POLL_CALL, END_SESSION, READ_SESSION]
    assert answered == ANSWER
    assert "(ReadTimeout)" in caplog.text


def test_a_sync_read_that_stalls_is_given_up_before_its_callers_wait_ends(host: Host) -> None:
    """Each wait of the request gets half of what is left, so one that follows a slow connection still ends in time."""
    took, answered = _browse(host, timeout=2.0)

    assert took < 1.7, "given up after half of the two seconds, not at their end"
    assert host.calls == [START_CALL, POLL_CALL, END_SESSION, READ_SESSION]
    assert answered == ANSWER


class _StalledRead(Anchor):
    """An Anchor whose answer to the session read never finishes arriving."""

    async def __call__(self, request: httpx.Request) -> httpx.Response:  # type: ignore[override]
        if (request.method, request.url.raw_path.decode()) == READ_SESSION:
            self.calls.append(READ_SESSION)
            await asyncio.Event().wait()
        return super().__call__(request)


async def test_an_async_read_that_stalls_is_cut_off_as_its_callers_wait_ends(caplog: pytest.LogCaptureFixture) -> None:
    """A request's timeout bounds each wait on the socket, not the whole reply, so the clock cancels the read."""
    api = _StalledRead()
    started = time.monotonic()

    with caplog.at_level(logging.DEBUG, logger="web_router.providers.anchor_browse"):
        response = await provider_on(api).abrowse(BrowseRequest(task=TASK), timeout=1.1)

    assert time.monotonic() - started < 1.4, "not held past the wait"
    assert api.calls == [START_CALL, POLL_CALL, END_SESSION, READ_SESSION]
    assert (response.answer, response.cost_usd, response.cost_source) == ANSWER
    assert "(TimeoutError)" in caplog.text


async def test_an_async_read_that_stalls_holds_an_answer_for_the_reads_own_wait_not_the_callers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Five seconds, shortened here: a caller who gave the task ten minutes is not kept that long for its cost."""
    monkeypatch.setattr(anchor_browse, "ANCHOR_SESSION_READ_WAIT", 1.0)
    api = _StalledRead()
    started = time.monotonic()

    response = await provider_on(api).abrowse(BrowseRequest(task=TASK), timeout=600)

    assert time.monotonic() - started < 1.4
    assert api.calls == [START_CALL, POLL_CALL, END_SESSION, READ_SESSION]
    assert (response.answer, response.cost_usd, response.cost_source) == ANSWER
