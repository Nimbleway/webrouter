"""A cut result's note names fetch_raw only when the caller can call it."""

from __future__ import annotations

from typing import Any

import pytest

from web_router.client import AsyncWebRouter
from web_router.constants import MCP_TOOL_EXTRACT, MCP_TOOL_FETCH_RAW, MCP_TOOL_SEARCH
from web_router.constants_live_data import MCP_TOOL_LIVE_DATA_SOURCE, MCP_TOOL_LIVE_DATA_SOURCES
from web_router.constants_mcp_context import ENV_MCP_TOOLS
from web_router.constants_mcp_raw import MCP_MSG_RAW_HINT, MCP_MSG_RAW_HINTS, MCP_MSG_RAW_NOT_SERVED
from web_router.constants_vendors_mcp import MCP_TOOL_CALL_VENDOR
from web_router.mcp.identity import LOCAL, Principal
from web_router.mcp.server import call_tool, list_tools
from web_router.mcp.shaping import result_budget
from web_router.mcp.tools import WebRouterTools
from web_router.types import ExtractedDocument, ExtractResponse, SearchResponse, SearchResult
from web_router.types_live_data import LiveDataSample, LiveDataSource, LiveDataSourcePage
from web_router.vendors.types import VendorResponse

pytestmark = pytest.mark.usefixtures("no_keys", "fake_live_data_provider")

LONG = "alpha beta gamma delta " * 4000
SCHEMA = {"type": "object", "properties": {f"field_{index}": {"type": "string"} for index in range(8000)}}
SOURCE = LiveDataSource(
    provider="fake", name="books", description=LONG, input_schema={"type": "object"}, output_schema=SCHEMA
)
SAMPLED = LiveDataSource(
    provider="fake", name="books", samples=[LiveDataSample(input={"url": LONG}, output={"title": "A"})]
)
ROWS = [{"id": index, "text": LONG[:200]} for index in range(2000)]
ANSWER: dict[str, Any] = {
    "vendor": "datadog",
    "endpoint": "datadog.monitors.list",
    "method": "GET",
    "status_code": 200,
    "url": "https://example.com",
}

SERVED = "search,extract,live_data_source,live_data_sources,call_data_api"
CUT = {
    MCP_TOOL_SEARCH: (
        "search",
        {"query": "q"},
        SearchResponse(
            provider="fake",
            query="q",
            results=[SearchResult(url=f"https://example.com/{i}", title=f"page {i}", content=LONG) for i in range(60)],
        ),
    ),
    MCP_TOOL_EXTRACT: (
        "extract",
        {"urls": ["https://example.com"]},
        ExtractResponse(provider="fake", documents=[ExtractedDocument(url="https://example.com", content=LONG)]),
    ),
    MCP_TOOL_LIVE_DATA_SOURCE: ("live_data_source", {"name": "books", "provider": "fake"}, SOURCE),
    MCP_TOOL_CALL_VENDOR: ("call_data_api", {"endpoint": "datadog.monitors.list"}, VendorResponse(**ANSWER, data=ROWS)),
}


async def _call(
    monkeypatch: pytest.MonkeyPatch,
    tool: str,
    stub: tuple[str, dict[str, Any], Any],
    *,
    allowlist: str | None,
    principal: Principal = LOCAL,
) -> dict[str, Any]:
    method, arguments, response = stub
    if allowlist is None:
        monkeypatch.delenv(ENV_MCP_TOOLS, raising=False)
    else:
        monkeypatch.setenv(ENV_MCP_TOOLS, allowlist)
    tools = WebRouterTools(AsyncWebRouter("auto"))

    async def answer(*_: Any, **__: Any) -> Any:
        return response

    monkeypatch.setattr(tools.router, method, answer)
    listed = {each.name for each in list_tools(tools, principal).tools}
    assert (MCP_TOOL_FETCH_RAW in listed) is (allowlist != SERVED and principal is LOCAL)
    result = await call_tool(tools, tool, arguments, principal)
    text = result.content[0].text  # type: ignore[union-attr]
    assert not result.is_error, text
    assert len(text) <= result_budget(tool)
    return dict(result.structured_content or {})


@pytest.mark.parametrize("tool", CUT)
async def test_a_server_without_fetch_raw_says_once_that_the_rest_cannot_be_returned(
    monkeypatch: pytest.MonkeyPatch, tool: str
) -> None:
    payload = await _call(monkeypatch, tool, CUT[tool], allowlist=SERVED)
    assert payload["truncated"] is True
    assert "fetch_raw" not in payload["note"]
    assert payload["note"].count(MCP_MSG_RAW_NOT_SERVED) == 1


@pytest.mark.parametrize("tool", CUT)
async def test_a_server_with_fetch_raw_points_the_agent_to_it(monkeypatch: pytest.MonkeyPatch, tool: str) -> None:
    payload = await _call(monkeypatch, tool, CUT[tool], allowlist=f"{SERVED},fetch_raw")
    assert payload["truncated"] is True
    assert "fetch_raw" in payload["note"]
    assert MCP_MSG_RAW_NOT_SERVED not in payload["note"]


async def test_the_default_profile_points_the_agent_to_fetch_raw(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = await _call(monkeypatch, MCP_TOOL_SEARCH, CUT[MCP_TOOL_SEARCH], allowlist=None)
    assert payload["note"].endswith(MCP_MSG_RAW_HINT)


async def test_a_caller_not_allowed_fetch_raw_is_not_pointed_to_it(monkeypatch: pytest.MonkeyPatch) -> None:
    caller = Principal("caller", frozenset({MCP_TOOL_SEARCH}))
    payload = await _call(
        monkeypatch, MCP_TOOL_SEARCH, CUT[MCP_TOOL_SEARCH], allowlist=f"{SERVED},fetch_raw", principal=caller
    )
    assert payload["truncated"] is True
    assert "fetch_raw" not in payload["note"]


@pytest.mark.parametrize("pages", [1, 3])
async def test_a_cut_read_does_not_point_a_caller_without_fetch_raw_to_its_text(
    monkeypatch: pytest.MonkeyPatch, pages: int
) -> None:
    documents = [ExtractedDocument(url=f"https://example.com/{n}", content=LONG) for n in range(pages)]
    stub = (
        "extract",
        {"urls": [each.url for each in documents]},
        ExtractResponse(provider="fake", documents=documents),
    )
    caller = Principal("caller", frozenset({MCP_TOOL_EXTRACT}))
    payload = await _call(monkeypatch, MCP_TOOL_EXTRACT, stub, allowlist=f"{SERVED},fetch_raw", principal=caller)
    assert payload["note"] == f"Cut to fit.{MCP_MSG_RAW_NOT_SERVED}"


async def test_a_source_listing_without_fetch_raw_still_names_the_other_way_to_its_samples(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = LiveDataSourcePage(provider="fake", sources=[SAMPLED])
    payload = await _call(
        monkeypatch, MCP_TOOL_LIVE_DATA_SOURCES, ("live_data_sources", {"provider": "fake"}, page), allowlist=SERVED
    )
    assert payload["sources"][0]["sample_inputs"] is None
    assert payload["note"].endswith("for one template's samples.")
    assert "fetch_raw" not in payload["note"]


async def test_a_binary_answer_names_fetch_raw_only_when_it_is_served(monkeypatch: pytest.MonkeyPatch) -> None:
    binary = VendorResponse(**ANSWER, content=b"\x89PNG", content_type="image/png")
    stub = ("call_data_api", {"endpoint": "datadog.monitors.list"}, binary)
    without = await _call(monkeypatch, MCP_TOOL_CALL_VENDOR, stub, allowlist=SERVED)
    assert without["data"] == f"4 bytes of image/png, not text.{MCP_MSG_RAW_NOT_SERVED}"
    with_raw = await _call(monkeypatch, MCP_TOOL_CALL_VENDOR, stub, allowlist=f"{SERVED},fetch_raw")
    assert "fetch_raw" in with_raw["data"]


@pytest.mark.parametrize("rows", [1, 2000])
async def test_the_note_on_images_left_out_names_fetch_raw_only_when_it_is_served(
    monkeypatch: pytest.MonkeyPatch, rows: int
) -> None:
    data = [{"favicon": "data:image/png;base64,iVBORw0KGgo=", "text": LONG[:200]}] * rows
    stub = ("call_data_api", {"endpoint": "datadog.monitors.list"}, VendorResponse(**ANSWER, data=data))
    without = await _call(monkeypatch, MCP_TOOL_CALL_VENDOR, stub, allowlist=SERVED)
    assert f"Inline images left out: {rows}." in without["note"]
    assert "fetch_raw" not in without["note"]
    assert without["note"].count(MCP_MSG_RAW_NOT_SERVED) == 1
    with_raw = await _call(monkeypatch, MCP_TOOL_CALL_VENDOR, stub, allowlist=f"{SERVED},fetch_raw")
    assert f"Inline images left out: {rows}." in with_raw["note"]
    assert with_raw["note"].count("fetch_raw") == 1


async def test_a_whole_vendor_answer_that_quotes_a_hint_is_left_as_it_came(monkeypatch: pytest.MonkeyPatch) -> None:
    quoting = VendorResponse(**ANSWER, text=f"Their docs say:{MCP_MSG_RAW_HINT} The end.")
    stub = ("call_data_api", {"endpoint": "datadog.monitors.list"}, quoting)
    payload = await _call(monkeypatch, MCP_TOOL_CALL_VENDOR, stub, allowlist=SERVED)
    assert payload["truncated"] is False
    assert payload["data"] == quoting.text


@pytest.mark.parametrize("hint", MCP_MSG_RAW_HINTS)
def test_what_replaces_a_hint_is_never_longer_so_a_fitted_result_stays_in_budget(hint: str) -> None:
    assert len(MCP_MSG_RAW_NOT_SERVED) <= len(hint.format(handle="", offset=0))
