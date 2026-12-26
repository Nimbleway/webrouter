"""The viewer page alone, as its connection goes and comes back, and as tabs change faster than pictures are drawn."""

from __future__ import annotations

import asyncio
import json

import pytest
from tests.gateway.browser.test_viewer_page import ASKED, Viewer, viewing
from tests.test_browser_actions import needs_chrome

pytestmark = [pytest.mark.browser, needs_chrome]


async def lose(viewer: Viewer, code: int = 4999) -> None:
    lost, viewer.socket = viewer.socket, None  # before it closes, as the page may be back at once
    await lost.close(code=code)


async def opened_again(viewer: Viewer, seconds_left: int = 800) -> None:
    async with asyncio.timeout(10):
        while viewer.socket is None:
            await viewer.page.wait_for_timeout(50)
    viewer.socket.send(json.dumps({"token": "t", "seconds_left": seconds_left}))


async def test_a_question_after_a_lost_connection_is_shown_and_keeps_the_keys() -> None:
    async with viewing() as viewer:
        viewer.told(dialog=ASKED)
        await viewer.page.wait_for_selector("#question[open]")
        await lose(viewer)
        await viewer.page.wait_for_selector("#question", state="hidden")
        await opened_again(viewer)
        viewer.told(dialog={**ASKED, "message": "Another?"})
        await viewer.pictured()
        await viewer.page.wait_for_selector("#notice", state="hidden")
        assert await viewer.page.text_content("#message") == "Another?"
        assert await viewer.page.is_visible("#question") and await viewer.focused() == "question"


@pytest.mark.parametrize("back", [False, True])
async def test_a_picture_still_being_drawn_as_the_connection_goes_is_not_shown(back: bool) -> None:
    async with viewing() as viewer:
        page = viewer.page
        await page.evaluate(
            """() => {
              const draw = window.createImageBitmap;
              const held = new Promise((go) => { window.go = go; });
              window.createImageBitmap = async (picture) => {
                window.drawing = true;
                await held;
                return draw(picture);
              };
            }"""
        )
        viewer.socket.send(await viewer.picture("red"))
        await page.wait_for_function("window.drawing")
        await lose(viewer)
        await page.wait_for_selector("text=The connection was lost")
        if back:
            await opened_again(viewer)
            viewer.told(url="https://bank.example.org/")  # by the same number, as they start again
            await page.wait_for_selector("text=bank.example.org")
        await page.evaluate("async () => { go(); await new Promise((done) => setTimeout(done, 200)); }")
        assert await page.is_visible("text=The connection was lost") and await page.is_visible("#screen.waiting")


async def test_the_tab_can_be_closed_only_once_the_page_is_back() -> None:
    async with viewing() as viewer:
        viewer.told(tabs=2)
        await viewer.page.wait_for_selector("#close-tab")
        await lose(viewer)
        await opened_again(viewer)
        await viewer.page.click("#close-tab")
        viewer.told(tabs=2, tab=3)
        await viewer.pictured()
        await viewer.page.wait_for_selector("#notice", state="hidden")
        await viewer.page.click("#close-tab")
        await viewer.sent({"type": "close_tab", "tab": 3})
        assert viewer.did == [{"token": "t"}, {"type": "close_tab", "tab": 3}]


async def test_a_page_too_busy_to_be_handed_over_is_asked_for_again_only_by_the_person() -> None:
    async with viewing() as viewer:
        await lose(viewer, 4002)
        await viewer.page.wait_for_selector("text=The page is busy")
        await viewer.page.click("text=Try again")
        await opened_again(viewer)
        viewer.told()
        await viewer.pictured()
        await viewer.page.wait_for_selector("#notice", state="hidden")
        assert viewer.did[0] == {"token": "t"}


async def test_nobody_connects_again_once_their_time_is_over() -> None:
    async with viewing() as viewer:
        viewer.socket.send(json.dumps({"token": "t", "seconds_left": 0}))
        await lose(viewer)
        await viewer.page.wait_for_selector("text=You no longer have the page")


async def test_a_picture_still_being_drawn_as_the_tab_changes_is_never_shown_as_the_new_tabs() -> None:
    async with viewing() as viewer:
        page = viewer.page
        await page.evaluate(
            """() => {
              const screen = document.getElementById("screen"), keys = document.getElementById("keys");
              window.shown = [];
              new MutationObserver(() => {  // presses a key as soon as the viewer takes one
                if (screen.classList.contains("waiting")) return;
                const [red] = screen.getContext("2d").getImageData(5, 5, 1, 1).data;
                shown.push([red > 128 ? "red" : "black", document.querySelector("#address bdi").textContent]);
                keys.dispatchEvent(new KeyboardEvent("keydown", {key: "a", code: "KeyA", keyCode: 65}));
              }).observe(screen, {attributes: true, attributeFilter: ["class"]});
            }"""
        )
        bank = {"url": "https://bank.example.org/", "tabs": 2, "tab": 2}
        old, new = await viewer.picture("red"), await viewer.picture("black")
        viewer.socket.send(old)
        viewer.told(**bank, width=0, height=0)
        viewer.told(**bank)
        viewer.socket.send(new)
        await viewer.sent({"key": "a", "tab": 2})
        assert await page.evaluate("shown") == [["black", "bank.example.org"]] and len(viewer.did) == 1
