"""What a person types in a real Chromium page is kept from the agent that gets the page back."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from tests.gateway.browser_worker.test_live import proxy
from tests.test_browser_actions import needs_chrome
from web_router_gateway.browser_worker.actions import Click, Goto, OpenSession, Press, Read, Snapshot, TakeScreenshot
from web_router_gateway.browser_worker.actions import Type as TypeText
from web_router_gateway.browser_worker.browser import browser_opener
from web_router_gateway.browser_worker.session import OnlySession

pytestmark = [pytest.mark.browser, needs_chrome]

SITE = "http://shop.example.com/"
ID = "a" * 20
FORM = """<title>Form</title><style>
      input { border: 0; outline: 0; transition: opacity 2s }
    </style>
    <input id=user aria-label=user style='color: green'><input id=code aria-label=code><input id=mine aria-label=mine>
    <div id=note contenteditable role=textbox aria-label=note></div><div id=host></div><p id=out></p>
    <script>
      const root = host.attachShadow({mode: 'closed'});
      root.innerHTML = '<input autofocus style="border: 0; outline: 0">'; window.inner = root.firstChild;
      if (top === self) document.body.append(Object.assign(document.createElement('iframe'),
        {src: 'http://frame.example.org/', height: 90}));
    </script>"""

Act = Callable[..., Awaitable[Any]]


async def in_control(page: str, person: Callable[[Any], Awaitable[None]], agent: Callable[[Act, Any], Any]) -> None:
    """Let ``person`` have the page, then ``agent``, who acts through the worker's own session."""
    async with proxy(page) as (address, _):
        session = OnlySession(browser_opener(address), lambda: None)
        await session.open(ID, OpenSession(timeout=120))

        async def act(name: str, action: Any) -> Any:
            return await session.act(ID, name, action)

        try:
            await act("goto", Goto(url=SITE))
            await act("type", TypeText(selector="#mine", text="agents"))
            await (await session.control(ID)).take_over()
            link = (await session.control(ID))._link
            await person(link.page)
            await (await session.control(ID)).hand_back()
            await agent(act, link)
        finally:
            await session.close(ID)


async def test_the_fields_a_person_typed_in_are_masked_and_the_agents_own_are_not() -> None:
    async def person(page: Any) -> None:
        await page.click("#user")
        await page.keyboard.type("joe")
        await page.click("#note")
        await page.keyboard.insert_text("pin")
        frame = page.frames[1]
        await frame.click("#code")
        await page.keyboard.type("42")

    async def agent(act: Act, link: Any) -> None:
        await act("type", TypeText(selector="#code", text="own"))
        tree = (await act("snapshot", Snapshot())).tree
        for shown in ('"mine" [ref=', ": agents", ": own"):
            assert shown in tree
        for typed in ("joe", "pin", ": 42", ': "42"'):
            assert typed not in tree
        assert tree.count("(hidden)") == 2  # a snapshot prints nothing of an editable box, masked or not

    await in_control(FORM, person, agent)


async def test_what_was_typed_is_replaced_wherever_the_page_repeats_it() -> None:
    async def person(page: Any) -> None:
        await page.click("#user")
        await page.keyboard.type("joe@example.com")
        await page.evaluate("user.remove(); out.textContent = document.title = 'Hi joe@example.com'")
        await page.evaluate("history.replaceState(0, '', '/?u=joe%40example.com')")

    async def agent(act: Act, link: Any) -> None:
        for name, action in (("read", Read()), ("read", Read(format="html")), ("snapshot", Snapshot())):
            result = await act(name, action)
            assert "joe" not in result.model_dump_json()
            assert "(hidden)" in result.url and result.title == "Hi (hidden)"

    await in_control(FORM, person, agent)


async def test_a_screenshot_shows_neither_what_was_typed_nor_how_long_it_is() -> None:
    async def person(page: Any) -> None:
        await page.click("#user")
        await page.keyboard.type("joe")
        await page.evaluate("inner.focus()")
        await page.keyboard.type("closed")
        await page.click("#mine")

    async def agent(act: Act, link: Any) -> None:
        async def shot() -> bytes:
            return bytes((await act("screenshot", TakeScreenshot())).png)

        before = await shot()
        styles = await link.page.evaluate("[user.getAttribute('style'), host.getAttribute('style') || '']")
        await link.page.evaluate("user.value = 'someone else'; inner.value = 'x'")
        after = await shot()
        await link.page.evaluate("mine.value = 'changed'")
        assert (before == after, before == await shot()) == (True, False)
        assert styles == ["color: green", ""]

    await in_control(FORM, person, agent)


async def test_a_second_person_and_a_new_page_are_watched_too_and_the_agent_never_is() -> None:
    async with proxy(FORM) as (address, _):
        session = OnlySession(browser_opener(address), lambda: None)
        await session.open(ID, OpenSession(timeout=120))
        try:
            await session.act(ID, "goto", Goto(url=SITE))
            link = (await session.control(ID))._link
            for text, field in (("first-text", "#user"), ("second-text", "#user"), ("third-text", "#code")):
                await (await session.control(ID)).take_over()
                assert link.page is not None
                await link.page.goto(f"{SITE}{text}") if text == "second-text" else None
                await link.page.click(field)
                await link.page.keyboard.type(text)
                await link.page.goto(SITE) if text == "third-text" else None  # known only as it was typed
                await (await session.control(ID)).hand_back()
            await session.act(ID, "click", Click(selector="#mine"))
            for key in "agents-own":
                await session.act(ID, "press", Press(key=key))
            tree = (await session.act(ID, "snapshot", Snapshot())).tree  # type: ignore[attr-defined]
        finally:
            await session.close(ID)

    said = "first-text second-text third-text agents-own"
    assert link.typed.texts.hide(said) == "(hidden) (hidden) (hidden) agents-own"
    assert ": agents-own" in tree and "second-text" not in tree


CHOICES = """<style>* { border: 0; outline: 0 }</style><input id=user><input id=mine>
    <select id=pick><option>one<option>two</select><input id=box type=checkbox>
    <input id=pages><div id=host></div><script>
      host.attachShadow({mode: 'open'}).innerHTML = '<input id=inner style="border: 0; outline: 0">';
      user.addEventListener('input', () => { pages.value = 'from-the-page'; pages.dispatchEvent(new Event('input')); });
    </script>"""


async def test_only_what_a_person_types_counts_and_each_text_of_a_field_does() -> None:
    marks = "[user, pick, box, pages, host.shadowRoot.firstChild].map((at) => !!at[Symbol.for('seen')])"

    async def person(page: Any) -> None:
        for text in ("first-text", "other-text"):
            await page.click("#user", click_count=3)
            await page.keyboard.type(text)
            await page.click("#inner")
        await page.keyboard.type("shadow-text")
        await page.focus("#pick")
        await page.keyboard.press("t")
        await page.click("#box")

    async def agent(act: Act, link: Any) -> None:
        assert await link.page.evaluate("[pick.value, box.checked]") == ["two", True]
        assert await link.page.evaluate(marks) == [True, False, False, False, True]
        assert link.typed.texts.hide("first-text other-text shadow-text from-the-page two") == (
            "(hidden) (hidden) (hidden) from-the-page two"
        )
        before = (await act("screenshot", TakeScreenshot())).png
        await link.page.evaluate("host.shadowRoot.firstChild.value = 'another'")
        assert (await act("screenshot", TakeScreenshot())).png == before

    await in_control(CHOICES, person, agent)
