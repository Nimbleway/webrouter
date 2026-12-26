"""Pictures leave out what holds a number a person typed, and show the rest of the page."""

from __future__ import annotations

from typing import Any

import pytest

from tests.gateway.browser_worker.test_live_typed import Act, in_control
from tests.gateway.browser_worker.test_live_typed_pages import FIELDS
from tests.test_browser_actions import needs_chrome
from web_router_gateway.browser_worker.actions import TakeScreenshot

pytestmark = [pytest.mark.browser, needs_chrome]

HOLDERS = """() => {
  document.body.innerHTML += `<style>* { font: 20px/20px monospace }</style><div id=page>card <span id=told></span>
    <b id=rest></b></div><select id=list style='width: 300px; appearance: none; border: 0'><option></select>
    <input id=hint><i id=odd></i>`;
  odd.append(document.createElementNS('urn:x', 'num'));  // which has no style of its own
  page.insertBefore(document.createElementNS('urn:x', 'num'), rest);
}"""


@pytest.mark.parametrize(
    "name",
    [
        "page.firstChild.data",
        "told.textContent",
        "list.options[0].text",
        "hint.placeholder",
        "odd.firstChild.textContent",
    ],
)
async def test_a_picture_leaves_out_what_holds_a_typed_number_and_nothing_around_it(name: str) -> None:
    async def person(page: Any) -> None:
        await page.focus("#user")
        await page.keyboard.type("40001234")

    async def agent(act: Act, link: Any) -> None:
        async def shot(script: str) -> bytes:
            await link.page.evaluate(script)
            return bytes((await act("screenshot", TakeScreenshot())).png)

        await link.page.evaluate(HOLDERS)
        before = await link.page.evaluate("getComputedStyle(page).visibility + getComputedStyle(rest).visibility")
        typed = await shot(f"rest.textContent = 'one'; {name} = '4000 1234'")
        assert typed == await shot(f"{name} = '4000-1234'")
        assert typed != await shot("rest.textContent = 'two'")
        assert (
            await link.page.evaluate("getComputedStyle(page).visibility + getComputedStyle(rest).visibility") == before
        )
        assert await link.page.evaluate("!document.querySelector('[style*=important]')")

    await in_control(FIELDS, person, agent)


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


async def test_the_field_a_person_left_the_cursor_in_keeps_it_while_a_picture_is_taken() -> None:
    async def person(page: Any) -> None:
        await page.focus("#user")
        await page.keyboard.type("40001234")

    async def agent(act: Act, link: Any) -> None:
        await link.page.evaluate("""() => {
          document.body.innerHTML += "<div id=page tabindex=0>4000 1234 <b>one</b></div>";
          page.focus();
          page.onblur = () => { document.title = 'left'; };
        }""")
        await act("screenshot", TakeScreenshot())
        assert await link.page.evaluate("document.activeElement.id + document.title") == "page"

    await in_control(FIELDS, person, agent)
