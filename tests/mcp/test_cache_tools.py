"""The MCP tools with a cache: ``max_age`` offered only when the server's router has one, and the ``cache`` block."""

from __future__ import annotations

from typing import Any

import pytest

from tests.mcp.conftest import ok_on, outcome
from web_router import AsyncWebRouter
from web_router.cache import AsyncMemoryCacheStore
from web_router.constants import (
    MCP_TOOL_ANSWER,
    MCP_TOOL_EXTRACT,
    MCP_TOOL_FETCH_RAW,
    MCP_TOOL_SEARCH,
)
from web_router.constants_cache import CACHE_ENV
from web_router.mcp.server import list_tools
from web_router.mcp.shaping_cache import cache_fields
from web_router.mcp.tools import WebRouterTools
from web_router.types import ExtractedDocument
from web_router.types_cache_info import CacheInfo

FAKE = "fake"
CACHED_TOOLS = (MCP_TOOL_SEARCH, MCP_TOOL_EXTRACT, MCP_TOOL_ANSWER)


@pytest.fixture
def cached(fake_provider: Any, fake_extract_provider: Any, fake_answer_provider: Any) -> WebRouterTools:
    return WebRouterTools(AsyncWebRouter(FAKE, cache=AsyncMemoryCacheStore()))


def _offered(session: WebRouterTools) -> dict[str, set[str]]:
    return {tool.name: set(tool.input_schema["properties"]) for tool in list_tools(session).tools}


def test_a_cache_adds_max_age_to_the_tools_it_serves_and_nothing_else(
    tools: WebRouterTools, cached: WebRouterTools, all_runnable: None
) -> None:
    without, with_cache = _offered(tools), _offered(cached)

    added = {name: with_cache[name] - offered for name, offered in without.items() if with_cache[name] != offered}
    assert added == {name: {"max_age"} for name in CACHED_TOOLS}


def test_a_caller_with_their_own_configuration_is_offered_max_age_only_with_their_own_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(CACHE_ENV, "memory")  # the server's, which such a caller's router never reads
    without = WebRouterTools(AsyncWebRouter(use_environment=False))
    with_cache = WebRouterTools(AsyncWebRouter(use_environment=False, cache=AsyncMemoryCacheStore()))

    assert not [name for name, offered in _offered(without).items() if "max_age" in offered]
    assert {name for name, offered in _offered(with_cache).items() if "max_age" in offered} == set(CACHED_TOOLS)


async def test_max_age_is_refused_where_the_router_has_no_cache(tools: WebRouterTools) -> None:
    refused, message = await outcome(tools, MCP_TOOL_SEARCH, query="hello", max_age=5)

    assert refused and "search does not take max_age, so nothing was run" in message
    assert "max_age" not in message.partition("It takes:")[2]


async def test_a_repeat_search_says_it_came_from_the_cache(cached: WebRouterTools) -> None:
    first = await ok_on(cached, MCP_TOOL_SEARCH, query="hello")
    second = await ok_on(cached, MCP_TOOL_SEARCH, query="hello", max_age=3600)
    fresh = await ok_on(cached, MCP_TOOL_SEARCH, query="hello", max_age=0)

    assert first["cache"] == {"status": "miss"}
    assert second["cache"]["status"] == "hit" and "age_s" in second["cache"]
    assert (second["cost_usd"], second["cost_source"]) == (0.0, "cached")
    assert fresh["cache"] == {"status": "miss", "reason": "max_age_0"}


async def test_each_extracted_page_says_whether_it_came_from_the_cache(cached: WebRouterTools) -> None:
    await ok_on(cached, MCP_TOOL_EXTRACT, urls=["https://example.com/a"])
    pages = await ok_on(cached, MCP_TOOL_EXTRACT, urls=["https://example.com/a", "https://example.com/b"])

    assert [page["cache"]["status"] for page in pages["documents"]] == ["hit", "miss"]


async def test_without_a_cache_a_result_carries_no_cache_block(tools: WebRouterTools) -> None:
    payload = await ok_on(tools, MCP_TOOL_SEARCH, query="hello")

    assert "cache" not in payload


@pytest.mark.parametrize(
    ("tool", "arguments", "kept"),
    [
        (MCP_TOOL_SEARCH, {"query": "hello"}, "results"),
        (MCP_TOOL_ANSWER, {"query": "who won"}, "answer"),
    ],
)
async def test_fetch_raw_returns_the_whole_of_a_cached_result(
    cached: WebRouterTools, tool: str, arguments: dict[str, Any], kept: str
) -> None:
    await ok_on(cached, tool, **arguments)
    hit = await ok_on(cached, tool, **arguments)
    whole = await ok_on(cached, MCP_TOOL_FETCH_RAW, handle=hit["handle"])

    assert hit["cache"]["status"] == "hit" and whole["raw"][kept]


async def test_fetch_raw_still_returns_the_vendors_payload_on_a_miss(cached: WebRouterTools) -> None:
    url = "https://example.com/a"
    live = await ok_on(cached, MCP_TOOL_EXTRACT, urls=[url])
    whole = await ok_on(cached, MCP_TOOL_FETCH_RAW, handle=live["handle"])

    assert whole["raw"] == [{"urls": [url]}]


def test_a_hits_age_is_rounded_for_the_model() -> None:
    page = ExtractedDocument(url="https://example.com/a", cache=CacheInfo(status="hit", age_s=1.23456))

    assert cache_fields(page) == {"cache": {"status": "hit", "age_s": 1.23}}


async def test_a_partly_cached_extract_takes_a_live_payload_json_cannot_hold(
    cached: WebRouterTools, monkeypatch: pytest.MonkeyPatch
) -> None:
    urls = ["https://example.com/a", "https://example.com/b"]
    await ok_on(cached, MCP_TOOL_EXTRACT, urls=urls[:1])
    extract = cached.router.extract

    async def with_objects(*args: Any, **kwargs: Any) -> Any:
        return (await extract(*args, **kwargs)).model_copy(update={"raw": [{"blob": b"\xff", "sdk": object()}]})

    monkeypatch.setattr(cached.router, "extract", with_objects)
    mixed = await ok_on(cached, MCP_TOOL_EXTRACT, urls=urls)
    whole = await ok_on(cached, MCP_TOOL_FETCH_RAW, handle=mixed["handle"])

    assert [(page["url"], page["cache"]["status"]) for page in whole["raw"]["documents"]] == [
        (urls[0], "hit"),
        (urls[1], "miss"),
    ]
    assert "object at" in whole["raw"]["raw"][0]["sdk"]
