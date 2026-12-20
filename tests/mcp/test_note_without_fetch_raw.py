"""A cut result's note names fetch_raw only on a server that serves it."""

from __future__ import annotations

import json
from typing import Any

import pytest

from tests.mcp.conftest import ok_on
from web_router.client import AsyncWebRouter
from web_router.constants import MCP_TOOL_SEARCH
from web_router.constants_mcp_context import ENV_MCP_TOOLS, MCP_MSG_RAW_HINT, MCP_MSG_RAW_NOT_SERVED
from web_router.mcp.tools import WebRouterTools
from web_router.types import SearchResponse, SearchResult

LONG = "alpha beta gamma delta " * 2000


def _long_search(**_: Any) -> SearchResponse:
    results = [SearchResult(url=f"https://example.com/{i}", title=f"page {i}", content=LONG) for i in range(60)]
    return SearchResponse(provider="fake", query="q", results=results, raw={"whole": LONG})


async def _cut_search(monkeypatch: pytest.MonkeyPatch, allowlist: str | None) -> dict[str, Any]:
    if allowlist is None:
        monkeypatch.delenv(ENV_MCP_TOOLS, raising=False)
    else:
        monkeypatch.setenv(ENV_MCP_TOOLS, allowlist)
    tools = WebRouterTools(AsyncWebRouter("auto"))

    async def search(**kwargs: Any) -> SearchResponse:
        return _long_search(**kwargs)

    monkeypatch.setattr(tools.router, "search", search)
    return await ok_on(tools, MCP_TOOL_SEARCH, query="q")


async def test_a_server_without_fetch_raw_does_not_point_the_agent_to_it(
    no_keys: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = await _cut_search(monkeypatch, "search")
    assert payload["truncated"] is True
    assert "fetch_raw" not in payload["note"]
    assert payload["note"].endswith(MCP_MSG_RAW_NOT_SERVED)


@pytest.mark.parametrize("allowlist", [None, "search,fetch_raw"], ids=["default-profile", "allowlist-with-it"])
async def test_a_server_with_fetch_raw_still_points_the_agent_to_it(
    no_keys: None, monkeypatch: pytest.MonkeyPatch, allowlist: str | None
) -> None:
    payload = await _cut_search(monkeypatch, allowlist)
    assert payload["truncated"] is True
    assert payload["note"].endswith(MCP_MSG_RAW_HINT)


async def test_the_note_without_fetch_raw_keeps_a_cut_result_within_its_fitted_size(
    no_keys: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    with_raw = await _cut_search(monkeypatch, "search,fetch_raw")
    without_raw = await _cut_search(monkeypatch, "search")
    assert len(json.dumps(without_raw)) <= len(json.dumps(with_raw))
