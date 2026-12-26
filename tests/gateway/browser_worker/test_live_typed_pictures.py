"""Pictures leave out what holds a number a person typed, and show the rest of the page."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from tests.gateway.browser_worker.test_live_typed import Act, in_control
from tests.gateway.browser_worker.test_live_typed_pages import FIELDS
from tests.test_browser_actions import needs_chrome
from web_router_gateway.browser_worker.actions import TakeScreenshot
from web_router_gateway.browser_worker.constants_typed import OWN_TEXTS_JS

pytestmark = [pytest.mark.browser, needs_chrome]

Shot = Callable[[str], Awaitable[bytes]]
HOLDERS = """() => {
  document.body.innerHTML += `<style>* { font: 20px/20px monospace }</style><div id=page>card <span id=told></span>
    <b id=rest></b><b id=unseen style='visibility: hidden'>x</b></div>
    <select id=list style='width: 300px; appearance: none; border: 0'><option></select>
    <input id=hint><i id=odd></i><span id=bare style='display: contents'></span><div id=host></div>
    <form id=ask><input name=style><input name=children><input name=childNodes><input name=matches>
      <input name=getAttribute><input name=shadowRoot></form>`;
  ask.prepend('');
  host.attachShadow({mode: 'open'}).innerHTML = '<style>div { visibility: visible }</style><div><slot></slot></div>';
  host.innerHTML = 'x<b>one</b>';
  host.shadowRoot.append(document.createElementNS('urn:x', 'num'));
  odd.append(document.createElementNS('urn:x', 'num'));  // which has no style of its own
  page.insertBefore(document.createElementNS('urn:x', 'num'), rest);
}"""
SEEN = "['page', 'rest', 'unseen'].map((id) => getComputedStyle(document.getElementById(id)).visibility).join()"


async def after_a_number(check: Callable[[Any, Shot], Awaitable[None]]) -> None:
    """Run ``check`` once a person typed 40001234 and gave the page back."""

    async def person(page: Any) -> None:
        await page.focus("#user")
        await page.keyboard.type("40001234")

    async def agent(act: Act, link: Any) -> None:
        async def shot(script: str) -> bytes:
            await link.page.evaluate(script)
            return bytes((await act("screenshot", TakeScreenshot())).png)

        await check(link.page, shot)

    await in_control(FIELDS, person, agent)


@pytest.mark.parametrize(
    "name",
    [
        "page.firstChild.data",
        "told.textContent",
        "list.options[0].text",
        "list.options[0].label",
        "hint.placeholder",
        "odd.firstChild.textContent",
        "bare.textContent",
        "host.firstChild.data",
        "host.shadowRoot.lastChild.textContent",
        "ask.firstChild.data",
    ],
)
async def test_a_picture_leaves_out_what_holds_a_typed_number_and_nothing_around_it(name: str) -> None:
    async def check(page: Any, shot: Shot) -> None:
        await page.evaluate(HOLDERS)
        typed = await shot(f"rest.textContent = 'one'; {name} = '4000 1234'")
        assert typed == await shot(f"{name} = '4000-1234'")
        assert typed == await shot("unseen.textContent = 'y'")
        assert typed != await shot("rest.textContent = 'two'")
        assert await page.evaluate(SEEN) == "visible,visible,hidden"
        assert not await page.evaluate("document.querySelectorAll('[style*=important]').length")

    await after_a_number(check)


async def test_a_picture_leaves_out_what_repeats_a_typed_number_and_shows_the_rest() -> None:
    async def check(page: Any, shot: Shot) -> None:
        await page.evaluate("document.body.innerHTML += '<p id=told style=color:red></p><textarea id=area></textarea>'")
        for name in ("told.textContent", "area.value"):
            typed = await shot(f"{name} = 'card 4000 1234'")
            assert typed == await shot(f"{name} = 'card 4000-1234'")
            assert await shot(f"{name} = 'card 9000 1234'") != await shot(f"{name} = 'card 9000 4321'")
        assert await page.evaluate("told.getAttribute('style')") == "color:red"

    await after_a_number(check)


async def test_a_page_that_is_no_html_has_its_repeats_left_out_too() -> None:
    async def check(page: Any, shot: Shot) -> None:
        await page.evaluate("""() => {
          const root = document.createElementNS('urn:x', 'num');  // which cannot be left out: it has no style
          const told = document.createElement('p');
          told.id = 'told';
          root.append('40001234', told);
          document.replaceChild(root, document.documentElement);
        }""")
        assert await shot("told.textContent = '4000 1234'") == await shot("told.textContent = '4000-1234'")

    await after_a_number(check)


async def test_a_page_whose_policy_forbids_style_attributes_shows_again_after_a_picture() -> None:
    async def check(page: Any, shot: Shot) -> None:
        await shot("""() => {
          document.body.innerHTML += '<div id=page>4000 1234 <b>one</b></div>';
          page.style.color = 'red';
          const policy = document.createElement('meta');
          Object.assign(policy, {httpEquiv: 'Content-Security-Policy', content: "style-src 'self'"});
          document.head.append(policy);
        }""")
        assert await page.evaluate("getComputedStyle(page).visibility + page.style.color") == "visiblered"

    await after_a_number(check)


async def test_a_picture_that_fails_early_leaves_what_the_last_one_restored(monkeypatch: pytest.MonkeyPatch) -> None:
    async def check(page: Any, shot: Shot) -> None:
        await shot("document.body.append('4000 1234')")
        monkeypatch.setattr("web_router_gateway.browser_worker.typed.OWN_TEXTS_JS", f"({OWN_TEXTS_JS})(0)")
        await shot("user.style.color = 'red'")
        assert await page.evaluate("document.getElementById('user').getAttribute('style')") == "color: red;"

    await after_a_number(check)


async def test_the_field_a_person_left_the_cursor_in_keeps_it_while_a_picture_is_taken() -> None:
    async def check(page: Any, shot: Shot) -> None:
        await shot("""() => {
          document.body.innerHTML += "<div id=page tabindex=0>4000 1234 <b>one</b></div>";
          page.focus();
          page.onblur = () => { document.title = 'left'; };
        }""")
        assert await page.evaluate("document.activeElement.id + document.title") == "page"

    await after_a_number(check)
