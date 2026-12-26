"""A person sees a real Chromium page over the worker's own HTTP API, and drives it."""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator
from typing import Any

import pytest
import uvicorn
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

from tests.gateway.browser_worker.test_live import proxy
from tests.test_browser_actions import needs_chrome
from web_router_gateway.browser_worker.actions import Goto, OpenSession
from web_router_gateway.browser_worker.app import build_app
from web_router_gateway.browser_worker.browser import browser_opener
from web_router_gateway.browser_worker.session import OnlySession

pytestmark = [pytest.mark.browser, needs_chrome]

ID = "a" * 20
PAGE = """<title>Form</title><body style='margin: 0; height: 3000px'>
    <input id=user style='position: absolute; left: 0; top: 0; width: 200px; height: 40px'><script>
      window.keys = [];
      for (const kind of ['keydown', 'keyup']) addEventListener(kind, (event) => keys.push([kind, event.key,
        event.code, event.keyCode, event.shiftKey, event.isTrusted]));
    </script>"""


class Seen:
    """What a viewer was sent."""

    def __init__(self, socket: ClientConnection) -> None:
        self.socket = socket
        self.tab = 0

    async def next(self, kind: type) -> Any:
        async with asyncio.timeout(10):
            while not isinstance(got := await self.socket.recv(), kind):
                if isinstance(got, str):
                    self.tab = json.loads(got)["tab"]
        if isinstance(got, bytes):
            return got
        self.tab = (state := json.loads(got))["tab"]
        return state

    async def do(self, **what: Any) -> None:
        """Do it to the tab that was told of last."""
        tab = {} if what["type"] == "answer" else {"tab": self.tab}
        await self.socket.send(json.dumps({**tab, **what}))


@contextlib.asynccontextmanager
async def serving(page: str = PAGE) -> AsyncIterator[tuple[OnlySession, str]]:
    """A session on ``page`` that a person has, and the address of its live view."""
    async with proxy(page) as (address, _):
        session = OnlySession(browser_opener(address), lambda: None)
        server = uvicorn.Server(uvicorn.Config(build_app(session), port=0, lifespan="off", log_level="warning"))
        running = asyncio.create_task(server.serve())
        while not server.started:
            await asyncio.sleep(0.01)
        port = server.servers[0].sockets[0].getsockname()[1]
        await session.open(ID, OpenSession(timeout=120))
        try:
            await session.act(ID, "goto", Goto(url="http://shop.example.com/"))
            await (await session.control(ID)).take_over()
            yield session, f"ws://127.0.0.1:{port}/session/{ID}/view"
        finally:
            await session.close(ID)
            server.should_exit = True
            await running


async def page_of(session: OnlySession) -> Any:
    return (await session.control(ID))._link.page


async def until(page: Any, ready: str) -> None:
    await page.wait_for_function(ready, timeout=5000)


async def test_a_person_sees_the_page_and_its_address() -> None:
    async with serving() as (session, address), connect(address) as socket:
        seen = Seen(socket)
        size = await (await page_of(session)).evaluate("({width: innerWidth, height: innerHeight})")
        state = {"url": "http://shop.example.com/", "width": 0, "height": 0, "tabs": 1, "tab": 1, "dialog": None}
        assert (await seen.next(str), await seen.next(str)) == (state, {**state, **size})
        assert (await seen.next(bytes))[:3] == b"\xff\xd8\xff"
        await (await page_of(session)).evaluate("history.pushState(0, '', '/next')")
        assert (await seen.next(str))["url"] == "http://shop.example.com/next"


async def test_pictures_go_on_for_as_long_as_the_page_changes() -> None:
    clock = "<h1 id=now></h1><script>setInterval(() => { now.textContent = Date.now(); }, 50)</script>"
    async with serving(clock) as (_, address), connect(address, max_size=None) as socket:
        for _ in range(10):  # Chromium sends no more than a few that nobody has said they got
            await Seen(socket).next(bytes)


async def test_the_mouse_the_keys_and_a_paste_reach_the_page() -> None:
    async with serving() as (session, address), connect(address) as socket:
        seen, page = Seen(socket), await page_of(session)
        await seen.next(bytes)
        at = {"type": "mouse", "x": 100, "y": 20, "button": "left", "clicks": 1}
        await seen.do(**at, event="mousePressed", buttons=1)
        await seen.do(**at, event="mouseReleased")
        shifted = {"type": "key", "key": "A", "code": "KeyA", "number": 65, "modifiers": 8}
        await seen.do(**shifted, down=True, text="A")
        await seen.do(**shifted, down=False)
        await seen.do(type="paste", text="bçd")
        for down in (True, False):
            await seen.do(type="key", key="Backspace", code="Backspace", number=8, down=down)
        await until(page, "user.value === 'Abç' && keys.length === 4")
        assert await page.evaluate("keys") == [
            ["keydown", "A", "KeyA", 65, True, True],
            ["keyup", "A", "KeyA", 65, True, True],
            ["keydown", "Backspace", "Backspace", 8, False, True],
            ["keyup", "Backspace", "Backspace", 8, False, True],
        ]
        await seen.do(type="wheel", x=600, y=400, dx=0, dy=300)
        await until(page, "scrollY === 300")


async def test_a_view_ends_when_the_person_loses_the_page_and_none_starts_before_they_have_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("web_router_gateway.browser_worker.control.HAND_BACK_SECONDS", 0.5)
    async with serving() as (session, address):
        async with connect(address) as socket:
            await Seen(socket).next(bytes)
            await (await session.control(ID)).hand_back()
            with pytest.raises(ConnectionClosed):
                async with asyncio.timeout(5):
                    while True:
                        await socket.recv()
        with pytest.raises(InvalidStatus):
            await connect(address)


async def test_what_a_person_sent_before_they_left_is_done_before_the_agent_has_the_page() -> None:
    changing = "<p id=now style='margin-top: 100px'></p><script>setInterval(() => now.append('.'), 10)</script>"
    async with serving(PAGE + changing) as (session, address):
        page = await page_of(session)
        async with connect(address) as socket:
            await page.focus("#user")
            await (seen := Seen(socket)).next(bytes)
            for number in range(40):
                await seen.do(type="paste", text=str(number % 10))
        await (await session.control(ID)).hand_back()
        assert await (await page_of(session)).evaluate("user.value") == "0123456789" * 4


async def test_a_new_view_ends_the_one_before() -> None:
    async with serving() as (_, address), connect(address) as first:
        await Seen(first).next(bytes)
        async with connect(address) as second:
            await Seen(second).next(bytes)
            async with asyncio.timeout(5):
                await first.wait_closed()


async def test_a_view_that_was_left_can_be_opened_again() -> None:
    async with serving() as (_, address):
        for _ in range(2):
            async with connect(address) as socket:
                await Seen(socket).next(bytes)


@pytest.mark.parametrize("sent", ['{"type": "key", "secret": "hunter2"}', "{"])
async def test_what_no_person_could_do_closes_the_view_and_is_not_logged(sent: str, caplog: Any) -> None:
    async with serving() as (_, address), connect(address) as socket:
        await socket.send(sent)
        async with asyncio.timeout(5):
            await socket.wait_closed()
    assert "no person could do" in caplog.text and "hunter2" not in caplog.text
