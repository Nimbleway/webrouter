"""A live view's own rules, away from the Gateway's API, and its connection to a worker."""

from __future__ import annotations

import asyncio
import contextlib
import ssl
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from starlette.websockets import WebSocket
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
    """One who does nothing."""

    def __init__(self) -> None:
        self.saw = asyncio.Event()

    async def send_text(self, data: str) -> None: ...

    async def send_bytes(self, data: bytes) -> None:
        self.saw.set()

    async def receive(self) -> dict[str, Any]:
        return await asyncio.Future()


@pytest.mark.parametrize("handed_back", [True, False])
async def test_what_a_person_did_just_before_they_left_still_counts(
    monkeypatch: pytest.MonkeyPatch, handed_back: bool
) -> None:
    did = ["a paste", *(['{"type": "hand_back"}'] if handed_back else [])]
    came = [{"type": "websocket.receive", "text": text} for text in did]
    came = [{"type": "websocket.connect"}, *came, *([{"type": "websocket.disconnect"}] if handed_back else [])]

    async def receive() -> dict[str, Any]:
        await asyncio.sleep(0.01)  # so the picture that cannot be sent comes first
        return came.pop(0) if came else await asyncio.Future()

    async def send(message: dict[str, Any]) -> None:
        if message["type"] == "websocket.send":
            raise OSError("they left")

    async def tell(_change: str) -> None: ...

    control, view = Control("worker", tell, time.monotonic), FakeView()
    live = LiveView("worker", control, view.connected, time.monotonic)
    person = WebSocket({"type": "websocket"}, receive, send)
    await person.accept()
    monkeypatch.setattr(c, "VIEWER_SECONDS", 5 if handed_back else 0.1)  # one whose leaving is never told is not kept
    async with asyncio.timeout(3):
        end = await live.show(person, live.start(live.link()) or "")
    assert (end, control.state()[0]) == ((End.HANDED_BACK, "agent") if handed_back else (End.LEFT, "nobody"))
    assert view.did == ["a paste"]


async def test_a_hand_back_counts_though_the_worker_ends_the_view_at_the_same_moment() -> None:
    class Gone(FakeView):
        async def __aiter__(self) -> AsyncIterator[str | bytes]:
            for nothing in ():
                yield nothing

    class HandsBack(Person):
        async def receive(self) -> dict[str, Any]:
            return {"type": "websocket.receive", "text": '{"type": "hand_back"}'}

    async def tell(_change: str) -> None: ...

    control = Control("worker", tell, time.monotonic)
    live = LiveView("worker", control, Gone().connected, time.monotonic)
    assert await live.show(HandsBack(), live.start(live.link()) or "") is End.HANDED_BACK
    assert control.state()[0] == "agent"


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


@pytest.mark.parametrize("time_over", [False, True])
async def test_a_hand_back_leaves_the_page_to_who_opened_a_newer_link(time_over: bool) -> None:
    now, leaves, closes, going, taken = 0.0, *(asyncio.Event() for _ in range(4))
    taken.set()

    class SlowToClose(FakeView):
        @contextlib.asynccontextmanager
        async def connected(self) -> AsyncIterator[FakeView]:
            async with super().connected() as view:
                yield view
                await closes.wait()

    class HandsBack(Person):
        async def receive(self) -> dict[str, Any]:
            await leaves.wait()
            return {"type": "websocket.receive", "text": '{"type": "hand_back"}'}

    async def tell(_change: str) -> None:
        going.set()
        await taken.wait()

    control = Control("worker", tell, lambda: now)
    live = LiveView("worker", control, SlowToClose().connected, lambda: now)
    first = asyncio.create_task(live.show(before := HandsBack(), live.start(live.link()) or ""))
    async with asyncio.timeout(5):
        await before.saw.wait()
        if time_over:  # the page is on its way to the second person as the first one hands it back
            now += c.PERSON_SECONDS
            going.clear()
            taken.clear()
        else:  # the second person has it before the first one's view has closed
            leaves.set()
            await asyncio.sleep(0.01)
        second = asyncio.create_task(live.show(after := Person(), live.start(live.link()) or ""))
        if time_over:
            await going.wait()
            leaves.set()
            closes.set()
            await asyncio.sleep(0.01)
            taken.set()
        await after.saw.wait()
        closes.set()
        assert await first is End.OVER and control.state()[0] == "person"
        second.cancel()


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
