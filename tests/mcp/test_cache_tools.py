"""The MCP tools with a cache: ``max_age`` offered only when the server's router has one, and the ``cache`` block."""

from __future__ import annotations

import json
from typing import Any

import pytest

from web_router import AsyncWebRouter
from web_router.cache import AsyncMemoryCacheStore
from web_router.constants import MCP_TOOL_ANSWER, MCP_TOOL_EXTRACT, MCP_TOOL_FETCH_RAW, MCP_TOOL_SEARCH
from web_router.constants_cache import CACHE_ENV
from web_router.mcp.env_credentials import credential_variables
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


def test_max_age_is_offered_only_where_the_router_has_a_cache(
    tools: WebRouterTools, cached: WebRouterTools, all_runnable: None
) -> None:
    without, with_cache = _offered(tools), _offered(cached)

    for name in CACHED_TOOLS:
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


@pytest.mark.parametrize(
    ("tool", "arguments", "kept"),
    [
        (MCP_TOOL_SEARCH, {"query": "hello"}, "results"),
        (MCP_TOOL_EXTRACT, {"urls": ["https://example.com/a"]}, "documents"),
        (MCP_TOOL_ANSWER, {"query": "who won"}, "answer"),
    ],
)
async def test_fetch_raw_returns_the_whole_of_a_cached_result(
    cached: WebRouterTools, tool: str, arguments: dict[str, Any], kept: str
) -> None:
    await call_tool(cached, tool, arguments)
    hit = _payload(await call_tool(cached, tool, arguments))
    whole = _payload(await call_tool(cached, MCP_TOOL_FETCH_RAW, {"handle": hit["handle"]}))

    assert whole["raw"][kept]


async def test_fetch_raw_returns_the_cached_pages_of_a_partly_live_extract(cached: WebRouterTools) -> None:
    urls = ["https://example.com/a", "https://example.com/b"]
    await call_tool(cached, MCP_TOOL_EXTRACT, {"urls": urls[:1]})
    mixed = _payload(await call_tool(cached, MCP_TOOL_EXTRACT, {"urls": urls}))
    whole = _payload(await call_tool(cached, MCP_TOOL_FETCH_RAW, {"handle": mixed["handle"]}))

    assert [page["url"] for page in whole["raw"]["documents"]] == urls


async def test_fetch_raw_still_returns_the_vendors_payload_on_a_miss(cached: WebRouterTools) -> None:
    url = "https://example.com/a"
    live = _payload(await call_tool(cached, MCP_TOOL_EXTRACT, {"urls": [url]}))
    whole = _payload(await call_tool(cached, MCP_TOOL_FETCH_RAW, {"handle": live["handle"]}))

    assert whole["raw"] == [{"urls": [url]}]


async def test_the_server_reads_the_cache_from_its_environment(
    fake_provider: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(CACHE_ENV, "memory")

    assert WebRouterTools().router.cache is not None
    assert CACHE_ENV not in credential_variables()  # so no .env file can turn a cache on


async def test_a_partly_cached_extract_takes_a_live_payload_json_cannot_hold(
    cached: WebRouterTools, monkeypatch: pytest.MonkeyPatch
) -> None:
    urls = ["https://example.com/a", "https://example.com/b"]
    await call_tool(cached, MCP_TOOL_EXTRACT, {"urls": urls[:1]})
    extract = cached.router.extract

    async def with_objects(*args: Any, **kwargs: Any) -> Any:
        return (await extract(*args, **kwargs)).model_copy(update={"raw": [{"blob": b"\xff", "sdk": object()}]})

    monkeypatch.setattr(cached.router, "extract", with_objects)
    mixed = _payload(await call_tool(cached, MCP_TOOL_EXTRACT, {"urls": urls}))
    whole = _payload(await call_tool(cached, MCP_TOOL_FETCH_RAW, {"handle": mixed["handle"]}))

    assert [page["cache"]["status"] for page in whole["raw"]["documents"]] == ["hit", "miss"]
    assert "object at" in whole["raw"]["raw"][0]["sdk"]
