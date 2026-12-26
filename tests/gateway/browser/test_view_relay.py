"""A live view's own rules, away from the Gateway's API, and its connection to a worker."""

from __future__ import annotations

import asyncio
import contextlib
import ssl
import time
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from tests.gateway.browser.fleet import gateway_certificates
from tests.gateway.browser.viewing import FakeView
from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed

from web_router_gateway.browser import constants as c
from web_router_gateway.browser.control import Control
from web_router_gateway.browser.live_view import End, LiveView
from web_router_gateway.browser.worker_view import worker_view
from web_router_gateway.browser.workers import _tls


class Person:
    """One who does nothing, and whose connection takes no picture when ``stuck``."""

    def __init__(self, *, stuck: bool = False) -> None:
        self.stuck, self.saw = stuck, asyncio.Event()

    async def send_text(self, data: str) -> None:
        if self.stuck:
            await asyncio.Event().wait()

    async def send_bytes(self, data: bytes) -> None:
        self.saw.set()

    async def iter_text(self) -> AsyncIterator[str]:
        await asyncio.Event().wait()
        yield ""


async def test_a_person_whose_connection_takes_no_picture_loses_the_page(monkeypatch: pytest.MonkeyPatch) -> None:
    async def tell(_change: str) -> None: ...

    monkeypatch.setattr(c, "VIEWER_SECONDS", 0.05)
    control = Control("worker", tell, time.monotonic)
    live = LiveView("worker", control, FakeView().connected, time.monotonic)
    async with asyncio.timeout(5):
        assert await live.show(Person(stuck=True), live.start(live.link()) or "") is End.LEFT
    assert control.state()[0] == "nobody"


async def test_a_token_ends_with_the_hand_back_under_way_and_a_new_link_does_not() -> None:
    going, done = asyncio.Event(), asyncio.Event()

    async def tell(change: str) -> None:
        if change == "handback":
            going.set()
            await done.wait()

    control = Control("worker", tell, time.monotonic)
    live = LiveView("worker", control, FakeView().connected, time.monotonic)

    async def opened_during_a_hand_back(token: str, person: Person) -> asyncio.Task[End]:
        going.clear()
        done.clear()
        handing = asyncio.create_task(control.to_agent())
        await going.wait()
        showing = asyncio.create_task(live.show(person, token or live.start(live.link()) or ""))
        await asyncio.sleep(0)
        done.set()
        await handing
        return showing

    token = live.start(live.link())
    assert token
    first = asyncio.create_task(live.show(person := Person(), token))
    async with asyncio.timeout(5):
        await person.saw.wait()
        assert await (await opened_during_a_hand_back(token, Person())) is End.TOO_LATE
        assert control.state()[0] == "agent" and await first is End.OVER

        await control.to_person()
        last = await opened_during_a_hand_back("", person := Person())
        await person.saw.wait()
        assert control.state()[0] == "person"
        last.cancel()


async def test_a_worker_gets_all_that_was_sent_before_the_end_of_its_view(tmp_path: Path) -> None:
    got: list[str | bytes] = []
    done = asyncio.Event()

    async def view(worker: ServerConnection) -> None:
        async def pictures() -> None:
            with contextlib.suppress(ConnectionClosed):
                while True:
                    await worker.send(b"picture" * 1000)

        sending = asyncio.create_task(pictures())
        async for message in worker:
            got.append(message)
        await sending
        done.set()

    gateway, sent = gateway_certificates(tmp_path), [str(number) for number in range(20)]
    own = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    own.load_cert_chain(tmp_path / "worker/tls.crt", tmp_path / "worker/tls.key")
    async with serve(view, "localhost", 0, ssl=own) as server, asyncio.timeout(5):  # a close may take 10
        url = f"https://localhost:{next(iter(server.sockets)).getsockname()[1]}"
        async with worker_view(url, _tls(gateway)) as worker:
            await anext(aiter(worker))
            for message in sent:
                await worker.send(message)
        await done.wait()
    assert got == sent
