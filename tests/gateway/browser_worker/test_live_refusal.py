"""What a session hands back when the proxy will not open a page: one fixed message."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from types import SimpleNamespace
from unittest.mock import Mock, PropertyMock

import pytest

from tests.gateway.browser_worker.conftest import HERE, Worker
from tests.test_browser_actions import needs_chrome
from web_router_gateway.browser_worker.actions import OpenSession
from web_router_gateway.browser_worker.browser import browser_opener
from web_router_gateway.browser_worker.constants import MSG_PROXY_REFUSED
from web_router_gateway.browser_worker.refusals import hide_refusals

NAMED = "10.0.0.1 denied by rule"
SITE = """<title>Shop</title><img src='http://private.example.com/'>
<iframe src='http://{frame}.example.com/'></iframe>"""
LATER = '<title>Shop</title><button onclick="setTimeout(() => {then}, 300)">Go</button>'
FRAMES = "document.body.append(Object.assign(document.createElement('iframe'), {src: 'http://private.example.com/'}))"
OPENS = "window.open('http://{host}.example.com/')"
PAGES = {
    "later-frame": LATER.format(then=FRAMES),
    "later-private": LATER.format(then=OPENS.format(host="private")),
    "later-down": LATER.format(then=OPENS.format(host="down")),
}


@contextlib.asynccontextmanager
async def proxy(refused: asyncio.Event | None = None) -> AsyncIterator[str]:
    """A proxy that refuses ``private`` (407), cannot reach ``down`` (502), and has a page that frames each.

    ``refused`` is set once it did either.
    """

    async def answer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        with contextlib.suppress(asyncio.IncompleteReadError, ConnectionError):
            url = (await reader.readuntil(b"\r\n\r\n")).decode().split()[1]
            host = url.removeprefix("http://").split(".")[0]
            status = {"private": "407 Refused", "down": "502 Bad gateway"}.get(host)
            page = NAMED if status else PAGES.get(host) or SITE.format(frame=host.removeprefix("frames-"))
            mark = f"X-Smokescreen-Error: {NAMED}\r\n" if status else ""
            head = f"HTTP/1.1 {status or '200 OK'}\r\n{mark}content-type: text/html\r\ncontent-length: {len(page)}"
            writer.write(f"{head}\r\nconnection: close\r\n\r\n{page}".encode())
            await writer.drain()
            if status and refused:
                refused.set()
        writer.close()

    server = await asyncio.start_server(answer, "127.0.0.1", 0)
    async with server:
        yield f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"


@pytest.mark.browser
@needs_chrome
@pytest.mark.parametrize("host", ["private", "down", "frames-private"])
async def test_a_refusal_by_the_proxy_never_reaches_the_client(worker: Worker, host: str) -> None:
    async with proxy() as address:
        worker.handle = await browser_opener(address)(OpenSession(timeout=60))  # type: ignore[assignment]
        await worker.post(HERE, {"timeout": 60})
        opened = await worker.post(f"{HERE}/goto", {"url": f"http://{host}.example.com/"})
        after = [await worker.post(f"{HERE}/{action}") for action in ("read", "snapshot")]
        await worker.client.delete(HERE)

    assert (opened.status_code, opened.json()["error"]["detail"]) == (403, MSG_PROXY_REFUSED)
    assert not any("10.0.0.1" in answer.text for answer in (opened, *after))


@pytest.mark.browser
@needs_chrome
async def test_a_page_with_a_refused_image_and_a_frame_that_is_down_is_still_read(worker: Worker) -> None:
    async with proxy() as address:
        worker.handle = await browser_opener(address)(OpenSession(timeout=60))  # type: ignore[assignment]
        await worker.post(HERE, {"timeout": 60})
        opened = await worker.post(f"{HERE}/goto", {"url": "http://frames-down.example.com/"})
        await worker.client.delete(HERE)

    assert (opened.status_code, opened.json()["title"]) == (200, "Shop")


@pytest.mark.browser
@needs_chrome
@pytest.mark.parametrize(
    ("host", "action", "status"),
    [
        ("later-frame", "goto", 200),  # what the page before met does not count against a new one
        ("later-frame", "read", 403),
        ("later-private", "read", 403),
        ("later-down", "read", 200),
    ],
)
async def test_what_a_page_opens_after_its_action_ended(worker: Worker, host: str, action: str, status: int) -> None:
    refused = asyncio.Event()
    async with proxy(refused) as address:
        worker.handle = await browser_opener(address)(OpenSession(timeout=60))  # type: ignore[assignment]
        await worker.post(HERE, {"timeout": 60})
        await worker.post(f"{HERE}/goto", {"url": f"http://{host}.example.com/"})
        await worker.post(f"{HERE}/click", {"selector": "button"})
        await asyncio.wait_for(refused.wait(), 10)
        await asyncio.sleep(0.5)  # the browser has the answer too
        body = {"url": "http://frames-down.example.com/"} if action == "goto" else None
        answer = await worker.post(f"{HERE}/{action}", body)
        await worker.client.delete(HERE)

    assert answer.status_code == status and "10.0.0.1" not in answer.text


def test_a_failure_to_tell_which_page_was_refused_is_not_hidden() -> None:
    page, request = Mock(), Mock()
    type(request).frame = PropertyMock(side_effect=RuntimeError("lost"))
    hide_refusals(page, Mock())
    check = page.context.on.call_args.args[1]
    with pytest.raises(RuntimeError, match="lost"):
        check(SimpleNamespace(headers={"x-smokescreen-error": NAMED}, status=502, request=request))
