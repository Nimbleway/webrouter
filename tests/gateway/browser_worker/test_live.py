"""A worker's browser on this machine's Chromium, behind a proxy that answers for every site."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator

import httpx
import pytest

from tests.gateway.browser_worker.conftest import HERE, Worker
from tests.providers._local_cdp import http_base
from tests.test_browser_actions import needs_chrome
from web_router_gateway.browser_worker.actions import OpenSession
from web_router_gateway.browser_worker.browser import browser_opener

SHOP = "<title>Shop</title><a href='http://shop.example.com/out'>out</a>"
OPENS = {
    "help": "window.open('/help')",
    "own": "window.open(window.URL.createObjectURL(new Blob(['<p>bill'], {type: 'text/html'})))",
    "out": "window.open('/out')",
    "later": "const tab = window.open('/later'); setTimeout(() => { tab.location = '/out'; }, 500)",
}


@contextlib.asynccontextmanager
async def proxy(page: str = SHOP) -> AsyncIterator[tuple[str, list[str]]]:
    """A proxy that answers ``page``, sends ``/out`` on to a private address, and lists what it was asked for."""
    asked: list[str] = []

    async def answer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        with contextlib.suppress(asyncio.IncompleteReadError, ConnectionError):
            url = (await reader.readuntil(b"\r\n\r\n")).decode().split()[1]
            asked.append(url)
            status = "302 Found\r\nlocation: http://10.0.0.1/" if url.endswith("/out") else "200 OK"
            head = f"HTTP/1.1 {status}\r\ncontent-type: text/html\r\ncontent-length: {len(page)}\r\nconnection: close"
            writer.write(f"{head}\r\n\r\n{page}".encode())
            await writer.drain()
        writer.close()

    server = await asyncio.start_server(answer, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    async with server:
        yield f"http://127.0.0.1:{port}", asked


@pytest.mark.browser
@needs_chrome
async def test_the_browser_sends_even_loopback_to_the_proxy() -> None:
    async with proxy() as (address, asked):
        browser = await browser_opener(address)(OpenSession(timeout=60))
        await browser.goto(f"{address}/")
        await browser.release()

    assert f"{address}/" in asked, "a proxy is asked for the whole address, a site for its path"


@pytest.mark.browser
@needs_chrome
async def test_a_page_cannot_send_udp_past_the_proxy() -> None:
    received: list[bytes] = []
    socket, _ = await asyncio.get_running_loop().create_datagram_endpoint(
        lambda: Receiver(received), local_addr=("127.0.0.1", 0)
    )
    port = socket.get_extra_info("sockname")[1]
    script = f"""<script>
        const call = new RTCPeerConnection({{iceServers: [{{urls: 'stun:127.0.0.1:{port}'}}]}});
        call.createDataChannel('x');
        call.createOffer().then((offer) => call.setLocalDescription(offer));
        setTimeout(() => {{ document.title = 'waited'; }}, 1500);
    </script>"""
    async with proxy(script) as (address, _):
        browser = await browser_opener(address)(OpenSession(timeout=60))
        await browser.goto("http://call.example.com/")
        await asyncio.sleep(2)
        title = (await browser.read()).title
        await browser.release()
    socket.close()

    assert (title, received) == ("waited", []), "the page's script ran, and nothing it sent arrived"


class Receiver(asyncio.DatagramProtocol):
    def __init__(self, received: list[bytes]) -> None:
        self._received = received

    def datagram_received(self, data: bytes, _addr: object) -> None:
        self._received.append(data)


@pytest.mark.browser
@needs_chrome
async def test_a_session_opens_a_site_that_speaks_only_http_and_no_private_address_behind_it(worker: Worker) -> None:
    async with proxy() as (address, _):
        worker.handle = await browser_opener(address)(OpenSession(timeout=60))  # type: ignore[assignment]
        assert (await worker.post(HERE, {"timeout": 60})).status_code == 201
        opened = await worker.post(f"{HERE}/goto", {"url": "http://shop.example.com/"})
        clicked = await worker.post(f"{HERE}/click", {"selector": "a"})
        await worker.client.delete(HERE)

    assert (opened.status_code, opened.json()["title"]) == (200, "Shop")
    assert (clicked.status_code, clicked.json()["error"]["type"]) == (403, "AddressRefused")


@pytest.mark.browser
@needs_chrome
@pytest.mark.parametrize("leaving", ["out", "later"], ids=["on its way", "later on"])
async def test_a_tab_sent_to_a_private_address_is_closed_and_no_other(worker: Worker, leaving: str) -> None:
    page = "".join(f'<button id={name} onclick="{script}"></button>' for name, script in OPENS.items())
    async with proxy(page) as (address, asked):
        worker.handle = await browser_opener(address)(OpenSession(timeout=60))  # type: ignore[assignment]
        await worker.post(HERE, {"timeout": 60})
        await worker.post(f"{HERE}/goto", {"url": "http://shop.example.com/"})
        try:
            tabs = await _click_and_wait_for_tabs(worker, asked, leaving)
        finally:
            await worker.client.delete(HERE)  # the proxy waits for the browser's connections

    assert "http://shop.example.com/help" in tabs
    assert any(url.startswith("blob:http://shop.example.com/") for url in tabs)


async def _click_and_wait_for_tabs(worker: Worker, asked: list[str], leaving: str) -> list[str]:
    """Open three tabs, and wait until the one sent to a private address is closed."""
    async with httpx.AsyncClient(base_url=http_base(worker.handle.cdp_url)) as devtools:
        for button in ("help", "own", leaving):
            await worker.post(f"{HERE}/click", {"selector": f"#{button}"})
        async with asyncio.timeout(10):
            while "http://10.0.0.1/" not in asked or len(tabs := await _tabs(devtools)) != 3:
                await asyncio.sleep(0.05)
    return tabs


async def _tabs(devtools: httpx.AsyncClient) -> list[str]:
    return [target["url"] for target in (await devtools.get("/json/list")).json() if target["type"] == "page"]
