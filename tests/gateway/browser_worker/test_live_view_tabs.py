"""What a login may put in a person's way, on real Chromium: tabs it opens, dialogs, dropdown lists and frames."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from websockets.asyncio.client import connect

from tests.gateway.browser_worker.test_live_view import ID, Seen, page_of, serving, until
from tests.test_browser_actions import needs_chrome

pytestmark = [pytest.mark.browser, needs_chrome]

OPENER = """<title>Shop</title><body style='margin: 0'><input id=user autofocus>
    <button style='position: absolute; left: 0; top: 100px; width: 200px; height: 40px'
      onclick="if (location.pathname === '/') window.open('/login'); else window.close()">Log in</button>"""


async def click(seen: Seen, x: int, y: int) -> None:
    for event, buttons in (("mousePressed", 1), ("mouseReleased", 0)):
        await seen.do(type="mouse", event=event, x=x, y=y, button="left", buttons=buttons, clicks=1)


async def told(seen: Seen, **expected: Any) -> dict[str, Any]:
    """The next state that is as ``expected``."""
    while True:
        state: dict[str, Any] = await seen.next(str)
        if expected.items() <= state.items():
            return state


async def test_a_person_sees_and_drives_the_tab_a_page_opens_and_then_the_page_again() -> None:
    async with serving(OPENER) as (session, address), connect(address) as socket:
        seen, page = Seen(socket), await page_of(session)
        await seen.next(bytes)
        await click(seen, 50, 120)
        await told(seen, url="http://shop.example.com/login", tabs=2, width=0)  # the picture is still the other tab's
        assert (await seen.next(bytes))[:3] == b"\xff\xd8\xff"
        await seen.do(type="paste", text="samantha")
        await until(page.context.pages[1], "user.value === 'samantha'")
        await click(seen, 50, 120)  # the login closes itself
        await told(seen, url="http://shop.example.com/", tabs=1)
        await seen.next(bytes)
        await page.focus("#user")
        await seen.do(type="paste", text="back")
        await until(page, "user.value === 'back'")
        assert (await session.control(ID))._link.typed.texts.holds("samantha")


async def test_a_person_can_close_a_tab_the_page_opened_but_not_the_page() -> None:
    async with serving(OPENER) as (session, address):
        page = await page_of(session)
        await page.evaluate("void open('/ad')")  # before anyone looks
        async with connect(address) as socket:
            seen = Seen(socket)
            await told(seen, url="http://shop.example.com/ad", tabs=2)
            await seen.do(type="close_tab")
            await told(seen, url="http://shop.example.com/", tabs=1)
            await seen.next(bytes)
            assert await page.evaluate("document.hasFocus()")
            await seen.do(type="close_tab")
            await seen.do(type="paste", text="still here")
            await until(page, "user.value === 'still here'")


async def test_what_was_meant_for_a_tab_is_not_done_in_the_one_that_opened_over_it() -> None:
    async with serving(OPENER) as (session, address), connect(address) as socket:
        seen, page = Seen(socket), await page_of(session)
        await seen.next(bytes)
        await click(seen, 50, 120)
        state = await told(seen, url="http://shop.example.com/login")
        await seen.next(bytes)
        await seen.do(type="paste", tab=state["tab"] - 1, text="for the first ")
        await seen.do(type="close_tab", tab=state["tab"] - 1)
        await seen.do(type="paste", text="for this one")
        await until(page.context.pages[1], "user.value === 'for this one'")
        assert await page.input_value("#user") == ""


async def test_a_tab_that_hangs_as_it_loads_is_told_of_and_can_be_closed() -> None:
    hangs = "<script>if (location.pathname === '/login') for (;;);</script>"
    async with serving(OPENER + hangs) as (_, address), connect(address) as socket:
        seen = Seen(socket)
        await seen.next(bytes)
        await click(seen, 50, 120)
        async with asyncio.timeout(10):
            await told(seen, tabs=2)
            await seen.do(type="close_tab")
            await told(seen, url="http://shop.example.com/", tabs=1)


async def test_a_question_tells_which_tab_asks_it_and_takes_only_its_own_answer() -> None:
    asks = OPENER + "<script>const ask = () => { document.title = prompt('Your password?', 'none'); }</script>"
    async with serving(asks) as (session, address), connect(address) as socket:
        seen, page = Seen(socket), await page_of(session)
        await seen.next(bytes)
        async with page.context.expect_page():
            await page.evaluate("void open('http://bank.example.org/login')")
        await told(seen, url="http://bank.example.org/login")
        await page.evaluate("void setTimeout(ask, 0)")
        asked = (await told(seen, url="http://bank.example.org/login", tabs=2))["dialog"]
        assert (asked["id"], asked["url"], asked["message"]) == (1, "http://shop.example.com/", "Your password?")
        await seen.do(type="answer", id=2, accept=True, text="not for this one")
        await seen.do(type="answer", id=1, accept=True, text="hunter2-9")
        await told(seen, dialog=None)
        await until(page, "document.title === 'hunter2-9'")
        typed = (await session.control(ID)).typed.texts
        assert typed.holds("hunter2-9") and not typed.holds("not for this one")


async def test_a_tab_that_hangs_can_be_closed() -> None:
    async with serving(OPENER) as (session, address), connect(address) as socket:
        seen, page = Seen(socket), await page_of(session)
        await seen.next(bytes)
        await click(seen, 50, 120)
        await told(seen, url="http://shop.example.com/login")
        await seen.next(bytes)
        await page.context.pages[1].evaluate("void setTimeout(() => { for (;;); }, 0)")
        await click(seen, 50, 120)
        await seen.do(type="close_tab")
        await told(seen, url="http://shop.example.com/", tabs=1)


@pytest.mark.parametrize(
    ("answer", "result"),
    [
        ({"accept": True, "text": "blue"}, "blue"),
        ({"accept": True, "text": "crimson"}, "crimson"),
        ({"accept": False, "text": "blue"}, "null"),
    ],
)
async def test_a_person_answers_the_pages_question(answer: dict[str, Any], result: str) -> None:
    asks = "document.title = String(prompt('Colour?', 'crimson'))"
    async with serving(f'<body onmousedown="{asks}"><input id=user autofocus>') as (session, address):
        page = await page_of(session)
        async with connect(address) as socket:
            seen = Seen(socket)
            await seen.next(bytes)
            await click(seen, 300, 300)
            asked = {
                **{"id": 1, "url": "http://shop.example.com/"},
                "kind": "prompt",
                "message": "Colour?",
                "text": "crimson",
            }
            await told(seen, dialog=asked)
            for _ in range(8):  # which the page takes none of, and which must not hold up the answer
                await seen.do(type="paste", text="unseen")
            await seen.do(type="answer", id=1, **answer)
            async with asyncio.timeout(4):
                await told(seen, dialog=None)
            await until(page, f"document.title === '{result}'")
            assert await page.input_value("#user") == ""
            typed = (await session.control(ID)).typed.texts
            assert typed.holds("blue") == (result == "blue") and not typed.holds("crimson")  # the page's own word


async def test_a_question_nobody_is_left_to_answer_does_not_hold_the_page() -> None:
    async with serving("<body onmousedown=\"document.title = String(confirm('Sure?'))\">") as (session, address):
        async with connect(address) as socket:
            seen = Seen(socket)
            await seen.next(bytes)
            await click(seen, 300, 300)
            while not (await told(seen))["dialog"]:
                pass
        await until(await page_of(session), "document.title === 'false'")


async def test_a_dropdown_list_is_drawn_in_the_page_until_the_agent_has_it_again() -> None:
    lists = "<body style='margin: 0'><select id=one size=1 style='width: 9em; height: 30px'><option>a<option>b</select>"
    async with serving(lists) as (session, address), connect(address) as socket:
        seen, page = Seen(socket), await page_of(session)
        await seen.next(bytes)
        await click(seen, 50, 15)
        await until(page, "one.matches(':open')")
        box = await page.locator("option").nth(1).bounding_box()
        await click(seen, round(box["x"] + 20), round(box["y"] + box["height"] / 2))
        await until(page, "one.value === 'b' && !one.matches(':open')")
        await (await session.control(ID)).hand_back()
        assert await (await page_of(session)).evaluate("getComputedStyle(one).appearance") != "base-select"


async def test_a_person_types_into_a_frame_of_another_site() -> None:
    shop = (
        "<body style='margin: 0'><script>document.write(location.hostname === 'shop.example.com' ? "
        "\"<iframe src='http://pay.example.org/' style='border: 0; width: 300px; height: 100px'></iframe>\" : "
        "\"<input id=card style='position: absolute; left: 0; top: 0; width: 200px; height: 40px'>\")</script>"
    )
    async with serving(shop) as (session, address), connect(address) as socket:
        seen, page = Seen(socket), await page_of(session)
        await seen.next(bytes)
        inner = page.frames[1]
        await inner.wait_for_selector("#card")
        async with asyncio.timeout(10):
            while await inner.input_value("#card") != "4111":
                await click(seen, 50, 20)
                await seen.do(type="paste", text="4111")
                await asyncio.sleep(0.5)
