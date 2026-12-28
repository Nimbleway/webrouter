"""``BrowserSessions(max_text=...)``: what a page can make the server search, keep and return."""

from __future__ import annotations

from typing import Any

import pytest

from tests.mcp.test_browser_secret_retention import _Handle
from web_router.constants import MCP_TOOL_BROWSER_GOTO, MCP_TOOL_BROWSER_READ
from web_router.constants_mcp_browser import MCP_MSG_BROWSER_READ_CUT, MCP_MSG_BROWSER_TEXT_CUT
from web_router.constants_mcp_raw import MCP_MSG_RAW_NOT_SERVED
from web_router.exceptions import BrowserActionError
from web_router.mcp.browser_actions import BrowserActions
from web_router.mcp.browsers import BrowserSessions, BrowserToolError
from web_router.mcp.handles import HandleStore
from web_router.mcp.raw_tool import without_raw_hints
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


async def test_a_read_keeps_the_limit_and_says_what_it_left_out() -> None:
    page = _Page(0)
    page.content = "word " * LIMIT
    handlers, store, session_id = await _on(page)

    answer = await handlers[MCP_TOOL_BROWSER_READ]({"session_id": session_id})

    kept = store.get(answer["handle"]).raw["content"]
    assert MCP_MSG_BROWSER_READ_CUT in answer["note"]
    assert kept.endswith(MCP_MSG_BROWSER_TEXT_CUT)
    assert len(kept) == LIMIT - len(URL) + len(MCP_MSG_BROWSER_TEXT_CUT)


@pytest.mark.parametrize("content", ["word" + MCP_MSG_BROWSER_TEXT_CUT, "see wss://host.example/ here"])
async def test_a_page_read_whole_is_not_said_to_be_cut(content: str) -> None:
    page = _Page(0)
    page.content = content
    handlers, _, session_id = await _on(page)

    answer = await handlers[MCP_TOOL_BROWSER_READ]({"session_id": session_id})

    assert MCP_MSG_BROWSER_READ_CUT not in answer.get("note", "")


async def test_a_long_page_is_not_said_to_be_whole_in_fetch_raw() -> None:
    page = _Page(0)
    page.title, page.content = "t" * 60_000, "word " * 40_000
    handlers, store, session_id = await _on(page, 50_000)

    answer = await handlers[MCP_TOOL_BROWSER_READ]({"session_id": session_id})
    handlers, _, session_id = await _on(page, None)
    whole = await handlers[MCP_TOOL_BROWSER_READ]({"session_id": session_id})

    assert MCP_MSG_BROWSER_READ_CUT in answer["note"] and "it all" not in answer["note"]
    assert MCP_MSG_BROWSER_READ_CUT not in whole["note"] and "continues the page text" in whole["note"]
    assert store.get(answer["handle"]).raw["content"] == MCP_MSG_BROWSER_TEXT_CUT  # the title used the limit up


async def test_a_caller_without_fetch_raw_is_not_pointed_to_it_for_a_cut_page() -> None:
    page = _Page(0)
    page.content = "word " * 100_000
    handlers, _, session_id = await _on(page, 200_000)

    answer = await handlers[MCP_TOOL_BROWSER_READ]({"session_id": session_id})
    assert answer["note"].count("fetch_raw") == 2
    without_raw_hints(answer)

    assert "fetch_raw" not in answer["note"]
    assert MCP_MSG_RAW_NOT_SERVED in answer["note"] and "its end is missing." in answer["note"]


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


async def test_a_cut_leaves_only_what_the_redactor_leaves_of_the_whole_text() -> None:
    page, limited, whole = _Page(0), BrowserSessions(max_text=LIMIT), BrowserSessions()

    async def opener() -> Any:
        return page

    await limited.open(opener)
    await whole.open(opener)
    nested = "https://host.example/s/abc?u=https://a.example/&token=hunter2"
    for secret in ("https://user:hunter2@host.example/", nested, "abc.example:9222/devtools/page/A", page.session_id):
        for before in range(LIMIT - 70, LIMIT):
            text = "x" * before + " " + secret + " and more" * 20
            assert whole.scrub(text)[0].startswith(limited.scrub(text)[0].removesuffix(MCP_MSG_BROWSER_TEXT_CUT))


@pytest.mark.parametrize("quote", [" ", "\n\n", '"', "<", "\u3000"])
def test_only_the_word_the_cut_falls_in_is_dropped(quote: str) -> None:
    text, _ = BrowserSessions(max_text=LIMIT).scrub(f"see {URL}{quote}" + "x" * LIMIT)

    assert text == f"see {URL}{quote}{MCP_MSG_BROWSER_TEXT_CUT}"


@pytest.mark.parametrize(("start", "kept"), [("", 5000), ("https://a.example/", 0)])
def test_a_page_without_spaces_is_kept_unless_it_holds_a_url(start: str, kept: int) -> None:
    text, _ = BrowserSessions(max_text=5000).scrub(start + "\u6587" * 6000)

    assert len(text) == kept + len(MCP_MSG_BROWSER_TEXT_CUT)
