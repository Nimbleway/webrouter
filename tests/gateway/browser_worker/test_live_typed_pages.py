"""Pages that draw their fields anew, or are too busy to answer, are masked like any other."""

from __future__ import annotations

from typing import Any

import pytest

from tests.gateway.browser_worker.test_live_typed import SITE, Act, in_control
from tests.test_browser_actions import needs_chrome
from web_router_gateway.browser_worker.actions import Goto, Snapshot, TakeScreenshot

pytestmark = [pytest.mark.browser, needs_chrome]

FIELDS = """<style>input { border: 0; outline: 0 }</style>
    <input id=user aria-label=user><input id=mine aria-label=mine><input id=again>"""
DRAWN_ANEW = """() => {
  const draw = (event) => {
    const next = event.target.cloneNode();
    next.value = event.target.value;
    next.addEventListener('input', draw);
    event.target.replaceWith(next);
    next.focus();
    next.setSelectionRange(99, 99);
  };
  again.addEventListener('input', draw);
}"""


async def test_a_field_drawn_anew_at_every_key_is_one_field() -> None:
    async def person(page: Any) -> None:
        await page.evaluate(DRAWN_ANEW)
        await page.focus("#user")
        await page.keyboard.type("password-one")
        await page.focus("#again")
        await page.keyboard.type("a-long-message-" * 4)
        for _ in range(10):
            await page.keyboard.press("Backspace")
        await page.keyboard.insert_text("er")

    async def agent(act: Act, link: Any) -> None:
        assert [len(texts) for texts in link.typed.texts._fields.values()] == [1, 2]  # not one for each key
        assert link.typed.texts.hide("password-one " + "a-long-message-" * 4) == "(hidden) (hidden)"

    await in_control(FIELDS, person, agent)


@pytest.mark.parametrize("anew", [False, True])
@pytest.mark.parametrize("done", ["page.keyboard.press('Enter')", "page.evaluate('mine.blur(); mine.focus()')"])
async def test_a_text_corrected_and_sent_is_known_after_it_is_deleted(done: str, anew: bool) -> None:
    async def person(page: Any) -> None:
        await page.evaluate("mine.value = ''")
        if anew:
            await page.evaluate(DRAWN_ANEW.replace("again.", "mine."))
        await page.focus("#mine")
        await page.keyboard.type("searched-forXY")
        for _ in range(2):
            await page.keyboard.press("Backspace")
        await eval(done, {"page": page})
        for _ in range(5):
            await page.keyboard.press("Backspace")

    async def agent(act: Act, link: Any) -> None:
        assert link.typed.texts.holds("searched-for") and not link.typed.texts.holds("searched-fo")

    await in_control(FIELDS, person, agent)


async def test_a_field_in_place_of_another_does_not_make_its_text_forgotten() -> None:
    async def person(page: Any) -> None:
        await page.focus("#user")
        await page.keyboard.type("joeann")
        await page.evaluate("user.remove(); mine.focus()")
        await page.keyboard.press("Enter")  # what stood there already is not the person's
        await page.focus("#again")
        await page.keyboard.insert_text("joeann.k")

    async def agent(act: Act, link: Any) -> None:
        assert link.typed.texts.hide("joeann joeann.k") == "(hidden) (hidden)"
        assert not link.typed.texts.holds("agents")

    await in_control(FIELDS, person, agent)


async def test_an_empty_field_in_place_of_one_that_was_emptied_is_not_the_persons() -> None:
    async def person(page: Any) -> None:
        await page.evaluate("mine.value = ''")
        await page.focus("#user")
        await page.keyboard.type("red shoes")
        await page.evaluate("user.value = ''; user.remove(); mine.focus()")
        await page.keyboard.press("Enter")
        await page.focus("#again")

    async def agent(act: Act, link: Any) -> None:
        await link.page.evaluate("mine.value = 'SAVE10'")
        assert "SAVE10" in (await act("snapshot", Snapshot())).tree

    await in_control(FIELDS, person, agent)


async def test_a_page_left_right_after_its_picture_shows_nothing_a_person_typed() -> None:
    async def person(page: Any) -> None:
        await page.focus("#user")
        await page.keyboard.type("4711")

    async def agent(act: Act, link: Any) -> None:
        snapshot = link.handle.snapshot

        async def then_leaves(**given: Any) -> Any:
            shown = await snapshot(**given)
            await link.page.goto(SITE + "next")
            return shown

        await act("goto", Goto(url=SITE))
        await link.page.evaluate("user.value = '4711'")
        link.handle.snapshot = then_leaves
        tree = (await act("snapshot", Snapshot())).tree
        assert "user" in tree and "4711" not in tree

    await in_control(FIELDS, person, agent)


async def test_a_key_in_a_list_the_person_only_passes_through_causes_no_error_in_the_page() -> None:
    errors: list[Any] = []

    async def person(page: Any) -> None:
        page.on("pageerror", lambda error: errors.append(error))
        await page.focus("#list")
        await page.keyboard.press("Enter")
        await page.focus("#again")
        await page.keyboard.type("a")

    async def agent(act: Act, link: Any) -> None:
        assert len(link.typed.texts._fields) == 1 and not errors

    await in_control(FIELDS + "<select id=list><option>one</select>", person, agent)


@pytest.mark.parametrize("name", ["main", "frame"])
async def test_a_page_too_busy_to_say_what_its_fields_hold_shows_none_a_person_typed_in(name: str) -> None:
    async def busy(link: Any, value: str) -> None:
        frame = link.page.frames[name == "frame"]
        await frame.evaluate("(value) => { user.value = value; }", value)
        await frame.evaluate("setTimeout(() => { const end = Date.now() + 2500; while (Date.now() < end); }), 0")

    async def person(page: Any) -> None:
        await page.focus("#user")
        await page.keyboard.type("4711")

    async def agent(act: Act, link: Any) -> None:
        await act("goto", Goto(url=SITE))
        await busy(link, "4711")
        assert "4711" not in (await act("snapshot", Snapshot())).tree
        await act("goto", Goto(url=SITE))
        await busy(link, "4711")
        shot = (await act("screenshot", TakeScreenshot())).png
        await link.page.frames[name == "frame"].evaluate("user.value = '0815'")
        assert (await act("screenshot", TakeScreenshot())).png == shot

    frame = "<iframe srcdoc='<style>input { border: 0 }</style><input id=user aria-label=user>'></iframe>"
    await in_control(FIELDS + (frame if name == "frame" else ""), person, agent)


async def test_a_picture_leaves_out_what_repeats_a_typed_number_and_shows_the_rest() -> None:
    async def person(page: Any) -> None:
        await page.focus("#user")
        await page.keyboard.type("40001234")

    async def agent(act: Act, link: Any) -> None:
        async def shot(script: str) -> bytes:
            await link.page.evaluate(script)
            return bytes((await act("screenshot", TakeScreenshot())).png)

        await link.page.evaluate("document.body.innerHTML += '<p id=told></p><textarea id=area></textarea>'")
        for name in ("told.textContent", "area.value"):
            typed = await shot(f"{name} = 'card 4000 1234'")
            assert typed == await shot(f"{name} = 'card 4000-1234'")
            assert await shot(f"{name} = 'card 9000 1234'") != await shot(f"{name} = 'card 9000 4321'")
        assert not await link.page.evaluate("told.getAttribute('style')")

    await in_control(FIELDS, person, agent)
