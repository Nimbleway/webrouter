"""``fetch_raw(text=true)``: the rest of a cut page's text, read on from where the result stopped."""

from __future__ import annotations

from typing import Any

import pytest

from tests.mcp.conftest import ok_on, outcome
from web_router.client import AsyncWebRouter
from web_router.constants import (
    ENV_MCP_MAX_CHARS,
    ENV_TAVILY_API_KEY,
    MCP_TOOL_BROWSER_READ,
    MCP_TOOL_EXTRACT,
    MCP_TOOL_FETCH_RAW,
    MCP_TOOL_SEARCH,
)
from web_router.constants_fetch_raw import MCP_TEXT_PAGE_MAX_CHARS
from web_router.constants_vendors import VENDOR_MASK
from web_router.mcp import raw_tool
from web_router.mcp.page_read import shape_read
from web_router.mcp.shaping import HandleStore, max_response_chars, render
from web_router.mcp.tools import WebRouterTools
from web_router.types import ExtractedDocument, ExtractResponse

KEY = "a-made-up-tavily-key-that-is-much-longer-than-its-mask"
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


def _offset(shaped: dict[str, Any]) -> int:
    return int(shaped["note"].split("offset=")[1].split()[0])


def _read(content: str, tool: str = MCP_TOOL_EXTRACT) -> tuple[HandleStore, dict[str, Any]]:
    store = HandleStore()
    document = ExtractedDocument(url="https://example.com/a", content=content)
    return store, shape_read(store, tool, ExtractResponse(provider="fake", documents=[document], raw=RAW))


async def test_a_masked_credential_before_the_cut_does_not_shift_where_the_text_continues(
    no_keys: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ENV_TAVILY_API_KEY, KEY)
    tools = WebRouterTools(AsyncWebRouter("auto"))
    tools.store, shaped = _read(f"{KEY} {PAGE}")
    offset = _offset(shaped)
    shown = shaped["documents"][0]["content"][:offset]
    page = await ok_on(tools, MCP_TOOL_FETCH_RAW, handle=shaped["handle"], text=True, offset=offset)
    assert f"{VENDOR_MASK} {PAGE}".startswith(shown + page["page"])


@pytest.mark.parametrize("cap", range(1_000, 1_012))
def test_a_cut_page_with_its_note_stays_within_the_cap(monkeypatch: pytest.MonkeyPatch, cap: int) -> None:
    monkeypatch.setenv(ENV_MCP_MAX_CHARS, str(cap))
    _, shaped = _read(PAGE)
    assert "offset=" in shaped["note"] and len(render(shaped)) <= max_response_chars()


async def test_paging_masks_the_text_again_only_when_a_credential_changed(
    tools: WebRouterTools, monkeypatch: pytest.MonkeyPatch
) -> None:
    masked: list[Any] = []
    mask = raw_tool.mask_configured
    monkeypatch.setattr(raw_tool, "mask_configured", lambda value: masked.append(value) or mask(value))
    shaped = await _cut(tools)
    for offset in (0, 100):
        await ok_on(tools, MCP_TOOL_FETCH_RAW, handle=shaped["handle"], text=True, offset=offset)
    assert masked == []
    monkeypatch.setenv(ENV_TAVILY_API_KEY, "w1 w2 w3 w4 w5 w6 w7")
    page = await ok_on(tools, MCP_TOOL_FETCH_RAW, handle=shaped["handle"], text=True)
    assert len(masked) == 1 and VENDOR_MASK in page["page"]


async def test_a_cut_browser_read_continues_as_text_too(tools: WebRouterTools) -> None:
    tools.store, shaped = _read(PAGE, MCP_TOOL_BROWSER_READ)
    page = await ok_on(tools, MCP_TOOL_FETCH_RAW, handle=shaped["handle"], text=True, offset=_offset(shaped))
    assert PAGE[_offset(shaped) :].startswith(page["page"])


async def test_a_credential_in_a_page_url_is_never_split_across_text_pages(
    no_keys: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ENV_TAVILY_API_KEY, KEY)
    tools = WebRouterTools(AsyncWebRouter("auto"))
    documents = [ExtractedDocument(url=f"https://example.com/{KEY}/{n}", content=PAGE) for n in range(2)]
    shaped = shape_read(tools.store, MCP_TOOL_EXTRACT, ExtractResponse(provider="fake", documents=documents, raw=RAW))
    text = tools.store.get(shaped["handle"]).text  # type: ignore[union-attr]
    assert text is not None and KEY not in text and text.count(VENDOR_MASK) == 2


async def test_a_browser_reads_text_pages_carry_no_session_url(
    tools: WebRouterTools, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_url = "wss://browser.example.com/devtools/browser/abc"

    async def run(*_: Any) -> ExtractedDocument:
        return ExtractedDocument(url="https://example.com/a", content=f"{session_url} {PAGE}")

    monkeypatch.setattr(tools.browsers, "run", run)
    monkeypatch.setattr(tools.browsers, "provider_of", lambda _: "fake")
    monkeypatch.setattr(tools, "_session_kwargs", lambda *_: ("s-1", {}, []))
    shaped = await tools._browser_read({})
    page = await ok_on(tools, MCP_TOOL_FETCH_RAW, handle=shaped["handle"], text=True)
    assert session_url not in page["page"] and "w1 " in page["page"]
