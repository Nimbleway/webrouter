"""``fetch_raw(text=true)``: the rest of a cut page's text, read on from where the result stopped."""

from __future__ import annotations

from typing import Any

import pytest

from tests.mcp.conftest import ok_on, outcome
from web_router.client import AsyncWebRouter
from web_router.constants import MCP_TOOL_EXTRACT, MCP_TOOL_FETCH_RAW, MCP_TOOL_SEARCH
from web_router.constants_fetch_raw import MCP_TEXT_PAGE_MAX_CHARS
from web_router.mcp.tools import WebRouterTools
from web_router.types import ExtractedDocument, ExtractResponse

PAGE = " ".join(f"w{i}" for i in range(12_000))
RAW = [{"url": "https://example.com/a", "html": "<p>page</p>"}]


@pytest.fixture
def tools(no_keys: None, monkeypatch: pytest.MonkeyPatch) -> WebRouterTools:
    tools = WebRouterTools(AsyncWebRouter("auto"))

    async def extract(urls: list[str], **_: Any) -> ExtractResponse:
        documents = [ExtractedDocument(url=url, content=f"{url} {PAGE}" if len(urls) > 1 else PAGE) for url in urls]
        return ExtractResponse(provider="fake", documents=documents, raw=RAW)

    monkeypatch.setattr(tools.router, "extract", extract)
    return tools


async def _cut(tools: WebRouterTools, *urls: str) -> dict[str, Any]:
    return await ok_on(tools, MCP_TOOL_EXTRACT, urls=list(urls or ["https://example.com/a"]))


async def test_a_cut_page_says_where_its_text_stopped_and_text_pages_continue_there_with_nothing_repeated(
    tools: WebRouterTools,
) -> None:
    shaped = await _cut(tools)
    shown = shaped["documents"][0]["content"]
    offset = int(shaped["note"].split("offset=")[1].split()[0])
    assert shaped["truncated"] and "text=true" in shaped["note"]
    assert PAGE.startswith(shown[:offset]) and offset > 0

    read, page = (
        PAGE[:offset],
        await ok_on(tools, MCP_TOOL_FETCH_RAW, handle=shaped["handle"], text=True, offset=offset),
    )
    while True:
        read += page["page"]
        if "next_offset" not in page:
            break
        assert "text=true" in page["note"], "the next page is asked for as text too"
        page = await ok_on(tools, MCP_TOOL_FETCH_RAW, handle=shaped["handle"], text=True, offset=page["next_offset"])
    assert read == PAGE


async def test_without_text_fetch_raw_still_returns_the_raw_payload(tools: WebRouterTools) -> None:
    shaped = await _cut(tools)
    raw = await ok_on(tools, MCP_TOOL_FETCH_RAW, handle=shaped["handle"])
    assert raw["raw"] == RAW


async def test_one_text_page_is_capped_whatever_max_chars_asks(tools: WebRouterTools) -> None:
    shaped = await _cut(tools)
    page = await ok_on(tools, MCP_TOOL_FETCH_RAW, handle=shaped["handle"], text=True, offset=0, max_chars=10**6)
    assert len(page["page"]) <= MCP_TEXT_PAGE_MAX_CHARS and page["next_offset"] == len(page["page"])


async def test_a_cut_read_of_several_pages_pages_their_text_joined_under_their_urls(tools: WebRouterTools) -> None:
    shaped = await _cut(tools, "https://example.com/a", "https://example.com/b")
    assert "text=true" in shaped["note"] and "offset=" not in shaped["note"]
    page = await ok_on(tools, MCP_TOOL_FETCH_RAW, handle=shaped["handle"], text=True)
    assert page["page"].startswith("# https://example.com/a\n\n")


async def test_text_on_a_handle_that_read_no_page_is_refused_with_a_reason(tools: WebRouterTools) -> None:
    record = tools.store.add(MCP_TOOL_SEARCH, raw={"results": []})
    failed, message = await outcome(tools, MCP_TOOL_FETCH_RAW, handle=record.handle, text=True)
    assert failed and "no page text" in message


async def test_text_past_the_end_is_refused(tools: WebRouterTools) -> None:
    shaped = await _cut(tools)
    failed, message = await outcome(tools, MCP_TOOL_FETCH_RAW, handle=shaped["handle"], text=True, offset=10**7)
    assert failed and "past the end" in message
