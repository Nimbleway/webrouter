"""``BrowserSessions(max_text=...)``: what a page can make the server search, keep and return."""

from __future__ import annotations

from typing import Any

import pytest

from tests.mcp.test_browser_secret_retention import _Handle
from web_router.constants import MCP_TOOL_BROWSER_GOTO, MCP_TOOL_BROWSER_READ
from web_router.constants_mcp_env import MCP_MSG_BROWSER_READ_CUT, MCP_MSG_BROWSER_TEXT_CUT
from web_router.exceptions import BrowserActionError
from web_router.mcp.browser_actions import BrowserActions
from web_router.mcp.browsers import BrowserSessions, BrowserToolError
from web_router.mcp.handles import HandleStore
from web_router.types import ExtractedDocument
from web_router.types_page import PageState

LIMIT = 100
URL = "https://example.com/"


class _Page(_Handle):
    title, content, provider = "", "", "steel"

    async def read(self) -> ExtractedDocument:
        return ExtractedDocument(url=URL, title=self.title, content=self.content, format="text")

    async def goto(self, url: str) -> PageState:
        if self.content:
            raise BrowserActionError("steel", self.session_id, "goto", self.content)
        return PageState(url=url, title=self.title)


async def _on(page: _Page, limit: int | None = LIMIT) -> tuple[dict[str, Any], HandleStore, str]:
    sessions, store = BrowserSessions(max_text=limit), HandleStore()

    async def opener() -> Any:
        return page

    handlers = BrowserActions(sessions, store.add, lambda _, arguments: dict(arguments)).handlers()
    return handlers, store, await sessions.open(opener)


@pytest.mark.parametrize(("limit", "cut"), [(LIMIT, True), (None, False)])
async def test_a_read_keeps_the_limit_and_says_what_it_left_out(limit: int | None, cut: bool) -> None:
    page = _Page(0)
    page.content = "word " * LIMIT
    handlers, store, session_id = await _on(page, limit)

    answer = await handlers[MCP_TOOL_BROWSER_READ]({"session_id": session_id})

    kept = store.get(answer["handle"]).raw["content"]
    assert (MCP_MSG_BROWSER_READ_CUT in answer.get("note", "")) is cut
    assert kept.endswith(MCP_MSG_BROWSER_TEXT_CUT) is cut
    assert len(kept) == (LIMIT - len(URL) + len(MCP_MSG_BROWSER_TEXT_CUT) if cut else len(page.content))


async def test_the_limit_holds_for_a_title_and_for_an_errors_text() -> None:
    page = _Page(0)
    page.title = "t" * 1000
    handlers, _, session_id = await _on(page)
    goto = {"session_id": session_id, "url": URL}

    state = await handlers[MCP_TOOL_BROWSER_GOTO](goto)
    page.content = "e" * 1000
    with pytest.raises(BrowserToolError) as failed:
        await handlers[MCP_TOOL_BROWSER_GOTO](goto)

    longest = LIMIT + len(MCP_MSG_BROWSER_TEXT_CUT)
    assert len(state["title"]) <= longest and len(str(failed.value)) <= longest


async def test_no_cut_hides_part_of_a_secret_from_the_redactor() -> None:
    page, sessions = _Page(0), BrowserSessions(max_text=LIMIT)

    async def opener() -> Any:
        return page

    await sessions.open(opener)
    for secret in ("https://user:hunter2@host.example/", page.session_id):
        for before in range(LIMIT - 40, LIMIT):
            text, _ = sessions.scrub("x" * before + " " + secret + " and more" * 20)
            assert "user" not in text and "backend" not in text, text


def test_the_text_after_a_whole_url_survives_the_cut() -> None:
    text, _ = BrowserSessions(max_text=LIMIT).scrub(f"see {URL} and " + "x" * LIMIT)

    assert text.startswith(f"see {URL} and x")
