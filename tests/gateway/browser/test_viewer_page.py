"""The viewer page alone, in a real browser: what it shows of a view that is told by hand, and what it sends."""

from __future__ import annotations

import base64
import contextlib
import json
from collections.abc import AsyncIterator
from typing import Any

import pytest
from starlette.applications import Starlette
from tests.gateway.browser.viewing import serving
from tests.test_browser_actions import needs_chrome

from web_router_gateway.api.viewer_page import viewer_routes

pytestmark = [pytest.mark.browser, needs_chrome]

STATE = {"url": "https://shop.example.com/cart", "width": 1280, "height": 720, "tabs": 1, "dialog": None}
ASKED = {"id": 1, "url": "https://bank.example.org/", "kind": "prompt", "message": "Your name?", "text": "none"}


class Viewer:
    """The page in a browser of its own, and the socket it opened."""

    def __init__(self, page: Any) -> None:
        self.page = page
        self.did: list[dict[str, Any]] = []
        self.socket: Any = None

    async def opened(self, port: int) -> None:
        def connected(socket: Any) -> None:
            self.socket = socket
            socket.on_message(lambda message: self.did.append(json.loads(message)))

        await self.page.route_web_socket("**/live-view", connected)
        await self.page.goto(f"http://127.0.0.1:{port}/v1/browser/live-view#code")
        await self.page.click("#start")
        await self.page.wait_for_function("document.querySelector('#notice').textContent.includes('Connecting')")
        self.socket.send(json.dumps({"token": "t", "seconds_left": 900}))
        self.told()
        await self.pictured()
        await self.page.wait_for_selector("#notice", state="hidden")
        self.did.clear()

    async def pictured(self) -> None:
        picture = await self.page.evaluate(
            "() => { const c = document.createElement('canvas'); [c.width, c.height] = [1280, 720];"
            "c.getContext('2d').fillRect(0, 0, 1280, 720); return c.toDataURL('image/jpeg').split(',')[1]; }"
        )
        self.socket.send(base64.b64decode(picture))

    def told(self, **changed: Any) -> None:
        self.socket.send(json.dumps({**STATE, **changed}))

    async def sent(self, *expected: dict[str, Any]) -> None:
        """Wait until the last messages have all of ``expected``, one for one."""
        for _ in range(100):
            last = self.did[-len(expected) :]
            if len(last) == len(expected) and all(
                e.items() <= got.items() for e, got in zip(expected, last, strict=True)
            ):
                return
            await self.page.wait_for_timeout(20)
        raise AssertionError(self.did)

    async def focused(self) -> str:
        return str(await self.page.evaluate("document.activeElement.id"))


@contextlib.asynccontextmanager
async def viewing(width: int = 1280, height: int = 720) -> AsyncIterator[Viewer]:
    from playwright.async_api import async_playwright

    async with serving(Starlette(routes=viewer_routes())) as port, async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel="chrome")
        viewer = Viewer(await browser.new_page(viewport={"width": width, "height": height}))
        viewer.page.set_default_timeout(5000)
        await viewer.opened(port)
        yield viewer


@pytest.mark.parametrize(("width", "height"), [(1280, 720), (1100, 560), (500, 900)])
async def test_the_whole_picture_fits_and_a_click_lands_where_it_was_made(width: int, height: int) -> None:
    async with viewing(width, height) as viewer:
        box = await viewer.page.locator("#screen").bounding_box()
        assert box["y"] + box["height"] <= height and box["x"] + box["width"] <= width
        assert abs(box["width"] / box["height"] - 1280 / 720) < 0.02
        await viewer.page.mouse.click(box["x"] + box["width"] / 4, box["y"] + box["height"] / 2)
        await viewer.sent({"event": "mousePressed"}, {"event": "mouseReleased"})
        pressed = viewer.did[-2]
        assert abs(pressed["x"] - 320) < 2 and abs(pressed["y"] - 360) < 2
        await viewer.page.mouse.wheel(0, 120)
        await viewer.sent({"type": "wheel", "dy": 120})


async def test_who_a_page_belongs_to_and_that_it_is_not_encrypted_are_never_cut_off() -> None:
    async with viewing(900) as viewer:
        viewer.told(url=f"http://accounts.example.com.{'a' * 60}.{'b' * 60}.evil.example/{'login/' * 60}")
        await viewer.page.wait_for_selector("text=Not encrypted")
        host = viewer.page.locator("#address b")
        fits = "(b) => [b.scrollWidth > b.clientWidth, getComputedStyle(b).direction, getComputedStyle(b).textOverflow]"
        assert await host.evaluate(fits) == [True, "rtl", "ellipsis"]
        viewer.told(url=f"https://shop.example.com/{'cart/' * 90}")
        await viewer.page.wait_for_selector("#address i", state="hidden")
        assert not (await host.evaluate(fits))[0]


async def test_a_narrow_window_still_shows_whose_page_it_is() -> None:
    async with viewing(375, 700) as viewer:
        viewer.told(url="http://shop.example.com/cart", tabs=2)
        await viewer.page.wait_for_selector("#close-tab")
        assert await viewer.page.locator("#address b").evaluate("(b) => b.scrollWidth <= b.clientWidth")
        assert await viewer.page.evaluate("document.documentElement.scrollWidth") <= 375


async def test_a_long_question_can_be_answered() -> None:
    async with viewing(1280, 560) as viewer:
        viewer.told(dialog={**ASKED, "message": "a line\n" * 60})
        await viewer.page.click("#yes")
        await viewer.sent({"type": "answer", "id": 1, "accept": True})


async def test_a_question_after_a_lost_connection_is_shown_and_keeps_the_keys() -> None:
    async with viewing() as viewer:
        viewer.told(dialog=ASKED)
        await viewer.page.wait_for_selector("#question[open]")
        lost = viewer.socket
        await lost.close(code=4999)
        await viewer.page.wait_for_selector("#question", state="hidden")
        while viewer.socket is lost:
            await viewer.page.wait_for_timeout(50)
        viewer.socket.send(json.dumps({"token": "t", "seconds_left": 800}))
        viewer.told(dialog={**ASKED, "message": "Another?"})
        await viewer.pictured()
        await viewer.page.wait_for_selector("#notice", state="hidden")
        assert await viewer.page.text_content("#message") == "Another?"
        assert await viewer.page.is_visible("#question") and await viewer.focused() == "answer"


async def test_a_question_says_who_asks_keeps_what_was_typed_and_lets_the_page_be_handed_back() -> None:
    async with viewing() as viewer:
        page = viewer.page
        viewer.told(dialog=ASKED)
        await page.wait_for_selector("text=A page in the tab of bank.example.org says")
        await page.fill("#answer", "Sam")
        viewer.told(dialog=ASKED, tabs=2)
        await page.click("#close-tab")
        await page.click("#hand-back")
        await viewer.sent({"type": "close_tab"}, {"type": "hand_back"})
        assert await page.input_value("#answer") == "Sam"
        await page.press("#answer", "Enter")
        await viewer.sent({"type": "answer", "id": 1, "accept": True, "text": "Sam"})
        viewer.told(dialog={**ASKED, "id": 2})  # the same question once more
        await page.wait_for_selector("#question[open]")
        assert await page.input_value("#answer") == "none"
        await page.keyboard.press("Escape")
        await viewer.sent({"type": "answer", "id": 2, "accept": False})
        assert await viewer.focused() == "keys"


async def test_a_tab_with_no_picture_yet_takes_nothing_and_can_be_closed() -> None:
    async with viewing() as viewer:
        viewer.told(url="https://pay.example.org/", width=0, height=0, tabs=2)
        await viewer.page.wait_for_selector("#screen.waiting")
        await viewer.page.keyboard.type("a")
        await viewer.page.click("#close-tab")
        await viewer.sent({"type": "close_tab"})
        viewer.told(url="https://pay.example.org/", tabs=1)  # its size, and still the other tab's picture
        await viewer.page.wait_for_selector("#close-tab", state="hidden")
        await viewer.page.click("#screen")
        await viewer.page.keyboard.type("a")
        assert len(viewer.did) == 1 and await viewer.page.is_visible("#screen.waiting")
        await viewer.pictured()
        await viewer.page.wait_for_selector("#screen:not(.waiting)")
        await viewer.page.keyboard.press("a")
        await viewer.sent({"key": "a", "down": True}, {"key": "a", "down": False})


async def test_keys_text_from_elsewhere_and_the_way_out_of_the_page() -> None:
    async with viewing() as viewer:
        page = viewer.page
        assert await viewer.focused() == "keys"
        await page.keyboard.press("Shift+A")
        await viewer.sent({"key": "A", "down": True, "text": "A"}, {"key": "A", "down": False}, {"key": "Shift"})
        await page.keyboard.insert_text("日本")  # as an input method or a paste does
        await viewer.sent({"type": "paste", "text": "日本"})
        await page.keyboard.insert_text("a" * 99_999 + "😀")  # cut within the last character
        await viewer.sent({"type": "paste", "text": "a" * 99_999 + "\ufffd"})
        await page.keyboard.down("b")
        await page.keyboard.press("F6")
        assert await viewer.focused() == "hand-back"
        await viewer.sent({"key": "b", "down": True}, {"key": "b", "down": False})
