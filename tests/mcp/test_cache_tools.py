"""The MCP tools with a cache: ``max_age`` offered only when the server's router has one, and the ``cache`` block."""

from __future__ import annotations

import json
from typing import Any

import pytest

from web_router import AsyncWebRouter
from web_router.cache import AsyncMemoryCacheStore
from web_router.constants import MCP_TOOL_ANSWER, MCP_TOOL_EXTRACT, MCP_TOOL_SEARCH
from web_router.mcp.server import call_tool, list_tools
from web_router.mcp.tools import WebRouterTools

FAKE = "fake"
CACHED_TOOLS = (MCP_TOOL_SEARCH, MCP_TOOL_EXTRACT, MCP_TOOL_ANSWER)


@pytest.fixture
def cached(fake_provider: Any, fake_extract_provider: Any, fake_answer_provider: Any) -> WebRouterTools:
    return WebRouterTools(AsyncWebRouter(FAKE, cache=AsyncMemoryCacheStore()))


def _offered(session: WebRouterTools) -> dict[str, set[str]]:
    return {tool.name: set(tool.input_schema["properties"]) for tool in list_tools(session).tools}


def _payload(result: Any) -> dict[str, Any]:
    assert not result.is_error, result.content[0].text
    return dict(json.loads(result.content[0].text))


def test_max_age_is_offered_only_where_the_router_has_a_cache(tools: WebRouterTools, cached: WebRouterTools) -> None:
    without, with_cache = _offered(tools), _offered(cached)

    listed = [name for name in CACHED_TOOLS if name in without and name in with_cache]
    assert MCP_TOOL_SEARCH in listed and MCP_TOOL_EXTRACT in listed
    for name in listed:
        assert "max_age" not in without[name]
        assert "max_age" in with_cache[name]


async def test_a_repeat_search_says_it_came_from_the_cache(cached: WebRouterTools) -> None:
    first = _payload(await call_tool(cached, MCP_TOOL_SEARCH, {"query": "hello"}))
    second = _payload(await call_tool(cached, MCP_TOOL_SEARCH, {"query": "hello", "max_age": 3600}))
    fresh = _payload(await call_tool(cached, MCP_TOOL_SEARCH, {"query": "hello", "max_age": 0}))

    assert first["cache"] == {"status": "miss"}
    assert second["cache"]["status"] == "hit" and "age_s" in second["cache"]
    assert (second["cost_usd"], second["cost_source"]) == (0.0, "cached")
    assert fresh["cache"] == {"status": "miss", "reason": "max_age_0"}


async def test_each_extracted_page_says_whether_it_came_from_the_cache(cached: WebRouterTools) -> None:
    await call_tool(cached, MCP_TOOL_EXTRACT, {"urls": ["https://example.com/a"]})
    pages = _payload(
        await call_tool(cached, MCP_TOOL_EXTRACT, {"urls": ["https://example.com/a", "https://example.com/b"]})
    )

    assert [page["cache"]["status"] for page in pages["documents"]] == ["hit", "miss"]


async def test_a_repeat_answer_says_it_came_from_the_cache(cached: WebRouterTools) -> None:
    await call_tool(cached, MCP_TOOL_ANSWER, {"query": "who won"})
    again = _payload(await call_tool(cached, MCP_TOOL_ANSWER, {"query": "who won"}))

    assert again["cache"]["status"] == "hit"


async def test_without_a_cache_a_result_carries_no_cache_block(tools: WebRouterTools) -> None:
    payload = _payload(await call_tool(tools, MCP_TOOL_SEARCH, {"query": "hello"}))

    assert "cache" not in payload
