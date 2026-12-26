"""Passing a real Chromium page between the agent and a person."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator

import pytest

from tests.gateway.browser_worker.test_live import proxy
from tests.test_browser_actions import needs_chrome
from web_router_gateway.browser_worker import control as control_module
from web_router_gateway.browser_worker import link as link_module
from web_router_gateway.browser_worker.actions import OpenSession
from web_router_gateway.browser_worker.browser import browser_opener
from web_router_gateway.browser_worker.control import AgentNotInControl, Control, TakeoverRefused
from web_router_gateway.browser_worker.link import Link

pytestmark = [pytest.mark.browser, needs_chrome]

SITE = "http://shop.example.com/"
BUSY = "const busy = (ms) => { const end = Date.now() + ms; while (Date.now() < end); };"
FORM = f"""<title>Form</title><input id=i autofocus><script>{BUSY}
    window.seen = [];
    for (const kind of ['keydown', 'keyup', 'input']) i.addEventListener(kind, () => seen.push(kind));
    i.addEventListener('keydown', () => busy(1e9), {{once: true}});
</script>"""
STUCK_FRAME = f"""<title>Framed</title><script>{BUSY}
    if (location.pathname === '/plain') document.title = 'Plain';
    else if (top === self) document.write("<iframe src='http://other.example.org/'></iframe>");
    else setInterval(() => busy(1e9), 1);
</script>"""


OPENER = """<title>Shop</title><button id=b onclick="window.open('http://pop.example.com/popup')">x</button>
    <script>if (location.pathname === '/popup') document.title = 'Popup'</script>"""


@contextlib.asynccontextmanager
async def driven(page: str) -> AsyncIterator[tuple[Control, Link, list[str]]]:
    """A browser the agent drives, open on ``page``, and what was told when it was lost."""
    lost: list[str] = []
    async with proxy(page) as (address, _):
        link = Link(await browser_opener(address)(OpenSession(timeout=120)), lambda: lost.append("lost"))
        control = Control(link)
        await link.connect()
        try:
            await control.act(lambda link: link.handle.goto(SITE))
            yield control, link, lost
        finally:
            await control.release()


async def test_nothing_of_the_agents_reaches_a_busy_page_once_a_person_has_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(control_module, "FINISH_SECONDS", 0.5)
    async with driven(FORM) as (control, link, lost):
        typing = asyncio.create_task(control.act(lambda link: link.handle.press("a")))
        await asyncio.sleep(0.3)
        await control.take_over()
        assert link.page is not None
        before = await link.page.evaluate("[seen.length, i.value]")
        await asyncio.sleep(1)
        after = await link.page.evaluate("[seen.length, i.value]")
        with pytest.raises(AgentNotInControl):
            await typing

    assert (before, lost) == (after, [])


async def test_a_person_keeps_the_page_they_finished_and_the_agent_goes_on_from_it() -> None:
    async with driven("<title>Login</title><input id=i>") as (control, link, lost):
        await control.take_over()
        assert link.page is not None
        await link.page.fill("#i", "typed")
        await link.page.evaluate("fetch('http://10.0.0.1/').catch(() => 0)")  # refused, and no reason to leave the page
        await control.hand_back()
        assert link.page is not None
        kept = await link.page.input_value("#i")
        state = await control.act(lambda link: link.handle.read())

    assert (kept, state.title, state.url, lost) == ("typed", "Login", SITE, [])


async def test_a_person_does_not_stay_on_an_address_a_page_may_not_open() -> None:
    async with driven("<title>Shop</title>") as (control, link, _):
        await control.take_over()
        assert link.page is not None
        with contextlib.suppress(Exception):  # the guard stops it, and that is how the caller hears of it
            await link.page.goto("http://10.0.0.1/")
        await control.hand_back()
        state = await control.act(lambda link: link.handle.read())

    assert "10.0.0.1" not in state.url


@pytest.mark.parametrize("before", [True, False])
async def test_nor_does_a_tab_the_page_opened_before_or_opens_for_them(before: bool) -> None:
    async with driven("<title>Shop</title>") as (control, link, _):
        assert link.page is not None
        if not before:
            await control.take_over()
        async with link.page.context.expect_page():
            await link.page.evaluate("void (window.tab = window.open('/other'))")
        if before:
            await control.take_over()  # over a connection of the person's own
        (tab,) = (page for page in link.page.context.pages if page is not link.page)
        await tab.wait_for_url("**/other")
        async with tab.expect_event("framenavigated", lambda _: tab.url == "about:blank", timeout=5000):
            await link.page.evaluate("void (tab.location = '/out')")  # leads to a private address


async def test_a_frame_that_never_answers_refuses_the_person_and_not_the_way_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in ("FINISH_SECONDS", "REST_SECONDS", "HAND_BACK_SECONDS"):
        monkeypatch.setattr(control_module, name, 1)
    async with driven(STUCK_FRAME) as (control, _, lost):
        for _ in range(2):
            with pytest.raises(TakeoverRefused):
                await control.take_over()
        with pytest.raises(AgentNotInControl):
            await control.act(lambda link: link.handle.read())

        await control.hand_back()
        state = await control.act(lambda link: link.handle.goto(f"{SITE}plain"))

    assert (state.title, lost) == ("Plain", [])


async def test_control_stays_on_its_own_page_when_that_has_opened_others() -> None:
    async with driven(OPENER) as (control, link, lost):
        for _ in range(4):
            await control.act(lambda link: link.handle.click(selector="#b"))
        assert link.page is not None
        while len(link.page.context.pages) < 5:
            await asyncio.sleep(0.05)
        for _ in range(3):  # a browser lists its pages in an order of its own
            await control.take_over()
            persons = link.page.url
            await control.hand_back()
            state = await control.act(lambda link: link.handle.read())
            assert (persons, state.url, state.title) == (SITE, SITE, "Shop")
            assert link.page is not None and len(link.page.context.pages) == 5  # none of them was stuck

    assert lost == []


@pytest.mark.parametrize("script", ["setTimeout(() => busy(1e9), 200)", "busy(1e9)"], ids=["later", "as it loads"])
async def test_another_tab_that_never_answers_does_not_keep_the_page_from_anyone(script: str) -> None:
    opener = f"""<title>Shop</title><button id=b onclick="window.open('http://pop.example.org/popup')">x</button>
        <script>{BUSY} if (location.pathname === '/popup') {{ {script} }}</script>"""
    async with driven(opener) as (control, link, lost):
        for change in (control.take_over, control.hand_back):
            assert link.page is not None
            if change == control.take_over:
                await control.act(lambda link: link.handle.click(selector="#b"))
            else:
                await link.page.click("#b")
            await asyncio.sleep(1)
            await change()
        state = await control.act(lambda link: link.handle.read())

    assert (state.title, lost) == ("Shop", [])


async def test_a_page_no_new_connection_reaches_is_known_to_be_cut_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(link_module, "TAKEOVER_SECONDS", 2)
    endless = "new Worker(URL.createObjectURL(new Blob(['while (true);'])))"
    async with driven("<title>Shop</title>") as (control, link, _):
        await control.take_over()
        assert link.page is not None and not link.cut
        await link.page.evaluate(f"{endless}; 0")
        await asyncio.sleep(1)
        await control.hand_back()
        assert link.cut
