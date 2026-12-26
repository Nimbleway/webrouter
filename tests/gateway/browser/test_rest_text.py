"""Text a page or a caller chose, in REST's answers and errors: left as it was, and always fit for JSON."""

from __future__ import annotations

import time
from typing import Any

import pytest
from tests.gateway.api.test_refusals import refusal
from tests.gateway.browser.conftest import Client, opened
from tests.gateway.browser.pages import URL
from tests.gateway.mcp.conftest import call

from web_router.providers.base import AsyncBrowserHandle
from web_router.types_page import PageSnapshot
from web_router_gateway.api.constants_browser import reworded

SESSIONS = "/v1/browser/sessions"


async def test_half_a_character_on_the_page_is_replaced_in_every_answer(
    gateway: Client, page: list[Any], page_text: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def snapshot(self: AsyncBrowserHandle, **_: Any) -> PageSnapshot:
        return PageSnapshot(url=URL, title="T\ud800", tree="A\ud800B")

    monkeypatch.setattr(AsyncBrowserHandle, "snapshot", snapshot)
    page_text("A\ud800B")
    async with gateway() as client:
        session_id = await opened(client)
        looked = (await client.post(f"{SESSIONS}/{session_id}/snapshot")).json()
        read = (await client.post(f"{SESSIONS}/{session_id}/read")).json()
        over_mcp = [
            await call(client, tool, {"session_id": session_id}) for tool in ("browser_read", "browser_snapshot")
        ]
        await client.delete(f"{SESSIONS}/{session_id}")
    assert (looked["title"], looked["tree"], read["document"]["content"]) == ("T?", "A?B", "A?B")
    assert "A?B" in over_mcp[0]["content"][0]["text"] and over_mcp[1]["content"][1]["text"] == "A?B"


async def test_an_error_keeps_the_callers_own_words(gateway: Client) -> None:
    async with gateway() as client:
        session = f"{SESSIONS}/{await opened(client)}"
        answer = await client.post(f"{session}/click", json={"ref": "browser_open"})
        assert "'browser_open'" in refusal(answer, 400, "invalid_request")["message"]
        await client.delete(session)


@pytest.mark.parametrize(
    ("text", "says"),
    [
        ("Tool 'browser_goto' needs a 'browser_read' argument.", "Tool 'goto' needs a 'browser_read' argument."),
        ("the page's end; browser_click it, or (browser_read)", "the page's end; click it, or (read)"),
        (
            "no 'http://a/browser_open?x=browser_click': browser_goto",
            "no 'http://a/browser_open?x=browser_click': goto",
        ),
        ("at http://a/browser_open?x=browser_click browser_goto", "at http://a/browser_open?x=browser_click goto"),
        (r"""no 'a\'s "b" browser_open' here: browser_goto""", r"""no 'a\'s "b" browser_open' here: goto"""),
        ("cut off in 'browser_open\\", "cut off in 'browser_open\\"),
        ("browser_request_takeover first", "POST /v1/browser/sessions/{session_id}/request-takeover first"),
        ("not browser_control", "not POST /v1/browser/sessions/{session_id}/control"),
    ],
)
def test_only_the_tools_a_message_itself_names_are_reworded(text: str, says: str) -> None:
    assert reworded(text) == says


@pytest.mark.parametrize("quotes", [" 'a", "\\'", "'\\", " '\"", "Tool '"])
def test_rewording_a_long_hostile_value_takes_no_time(quotes: str) -> None:
    began = time.monotonic()
    reworded(quotes * 200_000)
    assert time.monotonic() - began < 5
