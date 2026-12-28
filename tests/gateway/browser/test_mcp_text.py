"""A page's text in an answer: half a character is replaced, and an action's error is marked like its answer."""

from __future__ import annotations

from typing import Any

import pytest
from tests.gateway.browser.conftest import Client, opened
from tests.gateway.mcp.conftest import call, refused

from web_router.constants_mcp_instructions import MCP_UNTRUSTED_MARK
from web_router.exceptions import BrowserActionError
from web_router.providers.base import AsyncBrowserHandle
from web_router.types import ExtractedDocument
from web_router.types_page import PageSnapshot, PageState

URL = "https://example.com/"


@pytest.mark.parametrize(("end", "sent"), [("\ud83d", "?"), ("\U0001f389", "\U0001f389")], ids=["half", "whole"])
async def test_half_a_character_in_a_pages_text_is_replaced_and_the_rest_is_sent(
    gateway: Client, monkeypatch: pytest.MonkeyPatch, end: str, sent: str
) -> None:
    answers = {
        "goto": PageState(url=URL, title=f"title {end}"),
        "read": ExtractedDocument(url=URL, title=f"title {end}", content=f"party {end}", format="text"),
        "snapshot": PageSnapshot(url=URL, title=f"title {end}", tree=f"- text: party {end}"),
    }
    for name, answer in answers.items():

        async def act(self: AsyncBrowserHandle, *_: Any, _answer: Any = answer, **__: Any) -> Any:
            return _answer

        monkeypatch.setattr(AsyncBrowserHandle, name, act)
    async with gateway() as client:
        session = {"session_id": await opened(client)}
        went = await call(client, "browser_goto", {**session, "url": URL})
        read = await call(client, "browser_read", session)
        seen = await call(client, "browser_snapshot", session)
        raw = await call(client, "fetch_raw", {"handle": read["structuredContent"]["handle"]})
        await call(client, "browser_close", session)
    for answer in (went, seen):
        assert answer["structuredContent"]["title"] == f"title {sent}"
    assert read["structuredContent"]["documents"][0]["content"] == f"party {sent}"
    assert seen["content"][1]["text"] == f"- text: party {sent}"
    assert f"party {sent}" in raw["structuredContent"]["page"]


async def test_an_actions_error_carries_the_mark_its_answer_does(
    gateway: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def click(self: AsyncBrowserHandle, **_: Any) -> Any:
        raise BrowserActionError("steel", self.session_id, "click", "not clickable")

    monkeypatch.setattr(AsyncBrowserHandle, "click", click)
    async with gateway() as client:
        session = {"session_id": await opened(client)}
        error = refused(await call(client, "browser_click", {**session, "ref": "e1"}), "invalid_request")
        await call(client, "browser_close", session)
    assert "not clickable" in error["message"]
    assert error["details"] == MCP_UNTRUSTED_MARK
