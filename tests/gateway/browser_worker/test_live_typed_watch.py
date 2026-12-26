"""What a person types in a real Chromium page is known, whatever the page does with it."""

from __future__ import annotations

from typing import Any

import pytest

from tests.gateway.browser_worker.test_live import proxy
from tests.gateway.browser_worker.test_live_typed import ID, SITE, Act, in_control
from tests.test_browser_actions import needs_chrome
from web_router.exceptions import BrowserActionError
from web_router_gateway.browser_worker.actions import Goto, OpenSession, Press, Snapshot, TakeScreenshot
from web_router_gateway.browser_worker.browser import browser_opener
from web_router_gateway.browser_worker.control import TakeoverRefused
from web_router_gateway.browser_worker.session import OnlySession
from web_router_gateway.browser_worker.typed import Typed

pytestmark = [pytest.mark.browser, needs_chrome]

KEYS = """<style>* { border: 0; outline: 0 } ::selection { color: red; background: none }</style>
    <input id=user><input id=code>
    <input id=mine aria-label=mine><input id=again aria-label=again><textarea id=chat></textarea>
    <div id=note contenteditable></div>
    <div style="height: 9000px"></div><iframe loading=lazy src="http://frame.example.org/"></iframe>
    <script>
      const take = (event, text) => { event.preventDefault(); event.target.value += text; };
      user.addEventListener('keydown', (event) => {
        if (event.key === 'Enter') take(event, user.value = '');
        if (event.key.length === 1 && !event.ctrlKey && !event.metaKey) take(event, event.key);
      });
      code.addEventListener('beforeinput', (event) => take(event, event.data));
      note.addEventListener('keydown', (event) => { event.preventDefault(); note.textContent += event.key; });
      chat.addEventListener('keydown', (event) => { if (event.key === 'Enter') take(event, chat.value = ''); });
    </script>"""


async def test_text_a_page_puts_in_its_field_itself_is_known_and_a_frame_yet_to_load_is_no_obstacle() -> None:
    async def person(page: Any) -> None:
        await page.focus("#user")
        await page.keyboard.type("key-by-key")
        await page.keyboard.press("Enter")
        await page.focus("#code")
        await page.keyboard.insert_text("all-at-once")
        await page.focus("#chat")
        for text in ("first-message", "second-message"):
            await page.keyboard.type(text)
            await page.keyboard.press("Enter")
        await page.focus("#note")
        await page.keyboard.type("in-a-note")
        await page.evaluate("note.blur(); onkeydown = () => document.body.append('shown')")
        await page.keyboard.press("x")

    async def agent(act: Act, link: Any) -> None:
        said = "key-by-key all-at-once first-message second-message in-a-note"
        assert link.typed.texts.hide(said) == " ".join(["(hidden)"] * 5)
        assert await link.page.evaluate(
            "[!!document.body[Symbol.for('seen')], Symbol.for('webrouter.watch') in self]"
        ) == [
            False,
            False,
        ]
        assert (await act("screenshot", TakeScreenshot())).png

    await in_control(KEYS, person, agent)


async def test_a_field_the_page_drew_anew_with_the_same_text_is_masked() -> None:
    async def person(page: Any) -> None:
        await page.focus("#user")
        await page.keyboard.type("4711")

    async def agent(act: Act, link: Any) -> None:
        await act("goto", Goto(url=SITE))  # no field is marked in the new page
        await link.page.evaluate("user.value = '4711'; again.value = '4712'")
        shot = (await act("screenshot", TakeScreenshot())).png
        tree = (await act("snapshot", Snapshot(timeout=2))).tree  # the frame yet to load takes all of it
        assert "4711" not in tree and "4712" in tree
        await link.page.evaluate("user.select()")
        assert (await act("screenshot", TakeScreenshot())).png == shot

    await in_control(KEYS, person, agent)


async def test_what_a_page_made_of_the_text_and_what_was_typed_in_another_tab_is_known() -> None:
    async def person(page: Any) -> None:
        await page.focus("#again")
        await page.keyboard.type("4711")
        await page.wait_for_timeout(200)
        await page.focus("#chat")
        await page.keyboard.type("formatted")
        await page.wait_for_timeout(200)
        await page.evaluate("mine.focus(); chat.value = 'for-matted'; chat.remove()")
        await page.keyboard.type("next")
        await page.wait_for_timeout(200)
        await page.evaluate("again.value = '4711-0815'")
        async with page.expect_popup() as opened:
            await page.evaluate("void open('/other')")
        other = await opened.value
        await other.focus("#again")
        await other.keyboard.type("in-a-popup")

    async def agent(act: Act, link: Any) -> None:
        assert link.typed.texts.hide("4711-0815 for-matted in-a-popup") == "(hidden) (hidden) (hidden)"

    await in_control(KEYS, person, agent)


async def test_a_page_and_a_frame_written_during_the_takeover_are_watched_too() -> None:
    async def person(page: Any) -> None:
        await page.evaluate("""() => {
          document.open(); document.write('<input id=user aria-label=user><iframe id=box></iframe>'); document.close();
          const inner = box.contentDocument;
          inner.open(); inner.write('<input id=user aria-label=inner>'); inner.close();
        }""")
        for frame, text in zip(page.frames, ("in-the-page", "in-the-frame"), strict=True):
            await frame.click("#user")
            await page.keyboard.type(text)

    async def agent(act: Act, link: Any) -> None:
        tree = (await act("snapshot", Snapshot())).tree
        assert tree.count("(hidden)") == 2 and "in-the" not in tree

    await in_control(KEYS, person, agent)


async def test_a_watch_keeps_only_the_fields_still_there_and_ends_its_observer() -> None:
    async def person(page: Any) -> None:
        await page.evaluate("""() => {
          const {disconnect} = MutationObserver.prototype;
          window.ended = 0;
          MutationObserver.prototype.disconnect = function () { window.ended += 1; disconnect.call(this); };
        }""")
        await page.focus("#again")
        for key in "drawn":
            await page.keyboard.type(key)
            await page.evaluate("again.replaceWith(again.cloneNode()); again.focus()")
        await page.keyboard.type("anew")
        assert await page.evaluate("window[Symbol.for('webrouter.watch')]().length") == 1

    async def agent(act: Act, link: Any) -> None:
        assert await link.page.evaluate("window.ended") == 1

    await in_control(KEYS, person, agent)


@pytest.mark.parametrize("again", [False, True])
async def test_the_agent_is_not_watched_after_a_takeover_that_failed(
    monkeypatch: pytest.MonkeyPatch, again: bool
) -> None:
    watch = Typed.watch

    async def fails(self: Typed, page: Any) -> None:
        await watch(self, page)
        raise BrowserActionError("local", ID, "control", "it failed")

    monkeypatch.setattr(Typed, "watch", fails)
    async with proxy(KEYS) as (address, _):
        session = OnlySession(browser_opener(address), lambda: None)
        await session.open(ID, OpenSession(timeout=120))
        try:
            await session.act(ID, "goto", Goto(url=SITE))
            with pytest.raises(TakeoverRefused):
                await (await session.control(ID)).take_over()
            if again:
                monkeypatch.setattr(Typed, "watch", watch)
                await (await session.control(ID)).take_over()
            await (await session.control(ID)).hand_back()
            for key in ("Tab", "Tab", "Tab", *"agent"):
                await session.act(ID, "press", Press(key=key))
            tree = (await session.act(ID, "snapshot", Snapshot())).tree  # type: ignore[attr-defined]
        finally:
            await session.close(ID)

    assert "agent" in tree and "(hidden)" not in tree
