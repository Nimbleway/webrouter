"""A person opens the viewer page in a real browser, and drives an agent's page in another through it."""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient
from tests.gateway.api.conftest import TEAM
from tests.gateway.browser.conftest import Stand, app_of
from tests.gateway.browser.desk import SESSIONS, client_of
from tests.gateway.browser.test_live_view_chromium import certificates
from tests.gateway.browser.viewing import serving
from tests.test_browser_actions import needs_chrome

from web_router_gateway.auth import create_virtual_key

__all__ = ["certificates"]

SHOP = """<title>Shop</title><body style='margin: 0'>
    <input id=user style='position: absolute; left: 0; top: 0; width: 200px; height: 40px'
      oninput='document.title = this.value'>
    <button style='position: absolute; left: 0; top: 100px; width: 200px; height: 40px'
      onclick="window.open('/login')">Log in</button>
    <button style='position: absolute; left: 0; top: 200px; width: 200px; height: 40px'
      onclick="document.title = prompt('Colour?', 'red')">Ask</button>"""

pytestmark = [
    pytest.mark.browser,
    needs_chrome,
    pytest.mark.parametrize("certificates", [SHOP], indirect=True, ids=["shop"]),
]


@contextlib.asynccontextmanager
async def looking(stand: Stand, certificates: Path) -> AsyncIterator[tuple[Any, AsyncClient, AsyncClient, str]]:
    """The person's own browser tab, the agent, the customer's backend, and the session's path."""
    from playwright.async_api import async_playwright

    agent, backend = (create_virtual_key(stand.rig.engine, team=TEAM) for _ in range(2))
    workers = {"addresses": ["localhost"], "certificates": str(certificates), "minute_usd": 0.002}
    browser = {"enabled": True, "vendors": ["workers"], "workers": workers, "takeover_keys": [backend.kid]}
    app = app_of(stand, browser=browser)
    async with (
        client_of(app, agent.token) as own,
        client_of(app, backend.token) as other,
        serving(app) as port,
        async_playwright() as playwright,
    ):
        path = f"{SESSIONS}/{(await own.post(SESSIONS)).json()['session_id']}"
        await own.post(f"{path}/goto", json={"url": "http://shop.example.com/"})
        person = await (await playwright.chromium.launch(channel="chrome")).new_page(
            base_url=f"http://127.0.0.1:{port}"
        )
        person.set_default_timeout(15_000)
        try:
            yield person, own, other, path
        finally:
            await own.delete(path)


async def opened(person: Any, backend: AsyncClient, path: str) -> str:
    code = str((await backend.post(f"{path}/live-view")).json()["code"])
    await person.goto(f"/v1/browser/live-view#{code}")
    await person.click("#start")
    await person.wait_for_selector("#screen")
    return code


async def press(person: Any, x: int, y: int) -> None:
    """Click where the agent's page has ``x`` and ``y``, however large the picture is."""
    box = await person.locator("#screen").bounding_box()
    size = await person.evaluate("[document.querySelector('#screen').width, document.querySelector('#screen').height]")
    await person.mouse.click(box["x"] + x * box["width"] / size[0], box["y"] + y * box["height"] / size[1])


async def test_a_person_types_answers_and_hands_back(stand: Stand, certificates: Path) -> None:
    async with looking(stand, certificates) as (person, agent, backend, path):
        asked: list[str] = []
        person.on("request", lambda request: asked.append(request.url))
        person.on("websocket", lambda socket: asked.append(socket.url))
        code = await opened(person, backend, path)
        assert len(asked) >= 5 and code not in " ".join(asked[1:]) + person.url
        assert await person.text_content("#address b") == "shop.example.com"
        assert (await agent.post(f"{path}/snapshot", json={})).status_code == 409

        await press(person, 50, 20)
        await person.keyboard.type("Sam 1!")
        await person.keyboard.press("Shift+ArrowLeft")
        await person.keyboard.type("?")
        await press(person, 50, 220)
        await person.wait_for_selector("#question[open]")
        assert (await person.text_content("#message"), await person.input_value("#answer")) == ("Colour?", "red")
        assert await person.text_content("#asker") == "A page in the tab of shop.example.com says"
        await person.fill("#answer", "samantha")
        await person.click("#yes")
        await person.wait_for_selector("#question:not([open])", state="attached")

        await person.click("#hand-back")
        await person.wait_for_selector("text=You handed the page back")
        shown = (await agent.post(f"{path}/snapshot", json={})).json()
        assert shown["title"] == "(hidden)" and "(hidden)" in shown["tree"]
        assert "Sam 1" not in str(shown) and "samantha" not in str(shown)


async def test_a_person_follows_a_tab_and_closes_it(stand: Stand, certificates: Path) -> None:
    async with looking(stand, certificates) as (person, _, backend, path):
        await opened(person, backend, path)
        await press(person, 50, 120)
        await person.wait_for_selector("text=/login")
        await person.click("#close-tab")
        await person.wait_for_selector("#close-tab", state="hidden")
        assert "login" not in await person.text_content("#address")


async def test_a_lost_connection_is_opened_again_and_a_link_works_once(stand: Stand, certificates: Path) -> None:
    async with looking(stand, certificates) as (person, _, backend, path):
        await person.add_init_script(
            "const Real = WebSocket;"
            "WebSocket = class extends Real { constructor(url) { super(url); window.last = this; } }"
        )
        code = await opened(person, backend, path)
        await person.evaluate("last.close()")
        await person.wait_for_selector("text=Connecting again")
        await person.wait_for_selector("#notice", state="hidden")
        await press(person, 50, 120)
        await person.wait_for_selector("text=/login")

        await person.goto("about:blank")
        await person.goto(f"/v1/browser/live-view#{code}")
        await person.click("#start")
        await person.wait_for_selector("text=This link does not work")


async def test_no_other_site_can_show_the_page_inside_its_own(stand: Stand, certificates: Path) -> None:
    async with looking(stand, certificates) as (_, agent, _, _):
        for name in ("", "/viewer.js", "/inputs.js", "/viewer.css"):
            answer = await agent.get(f"/v1/browser/live-view{name}", headers={"Authorization": ""})
            assert answer.status_code == 200 and answer.headers["Cache-Control"] == "no-store"
            assert "frame-ancestors 'none'" in answer.headers["Content-Security-Policy"]
