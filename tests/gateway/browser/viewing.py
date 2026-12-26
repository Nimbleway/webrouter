"""A person at the Gateway's live view, and a worker's view that only records."""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator
from typing import Any

import pytest
from tests.gateway.browser.desk import Desk, desk
from tests.gateway.browser.fleet import fleet
from tests.gateway.browser.test_rest import ONE, documented
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

from web_router_gateway.browser import worker_session
from web_router_gateway.config.schema import GatewayConfig
from web_router_gateway.server.up import _listener

__all__ = ["desk", "fleet"]

PICTURE = b"\xff\xd8\xffpicture"
ADDRESS = '{"url": "http://shop.example.com/", "width": 800, "height": 600, "tabs": 1, "tab": 1, "dialog": null}'


class FakeView:
    """A worker's live view: it shows one picture, keeps what the person does, and ends once a new one begins."""

    def __init__(self) -> None:
        self.did: list[str] = []
        self.shown = 0
        self._out: asyncio.Queue[str | bytes | None] = asyncio.Queue()

    @contextlib.asynccontextmanager
    async def connected(self) -> AsyncIterator[FakeView]:
        self.end()
        self.shown += 1
        self._out = asyncio.Queue()
        for message in (ADDRESS, PICTURE):
            self._out.put_nowait(message)
        yield self

    async def send(self, message: str) -> None:
        self.did.append(message)

    async def __aiter__(self) -> AsyncIterator[str | bytes]:
        out = self._out
        while (message := await out.get()) is not None:
            yield message

    def end(self) -> None:
        self._out.put_nowait(None)


@pytest.fixture
def view(monkeypatch: pytest.MonkeyPatch) -> FakeView:
    view = FakeView()
    monkeypatch.setattr(worker_session, "worker_view", lambda _url, _tls: view.connected())
    return view


@pytest.fixture
async def socket_url(desk: Desk) -> AsyncIterator[str]:
    async with serving(desk.app) as port:
        yield f"ws://127.0.0.1:{port}/v1/browser/live-view"


@contextlib.asynccontextmanager
async def serving(app: Any) -> AsyncIterator[int]:
    """The port of ``app``'s real listener, at the level that logs the most."""
    server = _listener(app, GatewayConfig(logging={"level": "DEBUG"}))
    server.config.port = 0
    running = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.01)
    try:
        yield server.servers[0].sockets[0].getsockname()[1]
    finally:
        server.should_exit = True
        await running


async def link(desk: Desk) -> str:
    answer = documented(await desk.backend.post(f"{desk.path}/live-view"), "post", ONE + "/live-view")
    assert answer["seconds_left"] == 120
    return str(answer["code"])


async def started(socket: ClientConnection, **hello: str) -> dict[str, Any]:
    """The Gateway's answer to ``hello``, once the page is shown."""
    await socket.send(json.dumps(hello))
    async with asyncio.timeout(5):
        answer = json.loads(await socket.recv())
        assert (await socket.recv(), await socket.recv()) == (ADDRESS, PICTURE)
    return dict(answer)


async def closed(socket: ClientConnection) -> int | None:
    async with asyncio.timeout(5):
        with contextlib.suppress(ConnectionClosed):
            while True:
                await socket.recv()
    return socket.close_code


async def refused(url: str, hello: str | bytes) -> bool:
    async with connect(url) as socket:
        await socket.send(hello)
        return await closed(socket) == 1008


async def until_control(desk: Desk, holder: str) -> None:
    async with asyncio.timeout(5):
        while (await desk.control())[0] != holder:
            await asyncio.sleep(0.01)
