"""The MCP tools with a cache: ``max_age`` offered only when the server's router has one, and the ``cache`` block."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from web_router import AsyncWebRouter
from web_router.cache import AsyncMemoryCacheStore
from web_router.constants import (
    MCP_TOOL_ANSWER,
    MCP_TOOL_EXTRACT,
    MCP_TOOL_FETCH_RAW,
    MCP_TOOL_LOAD_ENV,
    MCP_TOOL_SEARCH,
)
from web_router.constants_cache import CACHE_ENV
from web_router.exceptions import ConfigurationError
from web_router.mcp.server import call_tool, list_tools
from web_router.mcp.shaping_cost import cache_fields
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


def _payload(result: Any) -> dict[str, Any]:
    assert not result.is_error, result.content[0].text
    return dict(json.loads(result.content[0].text))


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


@pytest.fixture
def env_file(isolated_home: Path) -> Path:
    path = isolated_home / "keys.env"
    path.write_text(f"TAVILY_API_KEY=k\n{CACHE_ENV}=memory\n")
    return path


async def test_a_loaded_env_file_never_turns_a_cache_on(tools: WebRouterTools, env_file: Path) -> None:
    before = tools.router
    loaded = _payload(await call_tool(tools, MCP_TOOL_LOAD_ENV, {"path": str(env_file)}))

    assert loaded["loaded"] == ["TAVILY_API_KEY"]
    assert tools.router is not before and tools.router.cache is None


async def test_loading_keys_keeps_the_cache_and_what_it_holds(cached: WebRouterTools, env_file: Path) -> None:
    await call_tool(cached, MCP_TOOL_SEARCH, {"query": "hello", "provider": FAKE})
    before, cache = cached.router, cached.router.cache
    await call_tool(cached, MCP_TOOL_LOAD_ENV, {"path": str(env_file)})
    again = _payload(await call_tool(cached, MCP_TOOL_SEARCH, {"query": "hello", "provider": FAKE}))

    assert cached.router is not before and cached.router.cache is cache
    assert again["cache"]["status"] == "hit"


def test_a_rebuild_that_fails_leaves_the_session_as_it_was(fake_provider: Any) -> None:
    def fails() -> AsyncWebRouter:
        raise ConfigurationError("no router")

    router = AsyncWebRouter(FAKE)
    session = WebRouterTools(router, router_factory=fails)
    with pytest.raises(ConfigurationError, match="no router"):
        session.rebuild()

    assert session.router is router and not session._retired


async def test_a_cache_the_server_opened_is_closed_with_it_after_a_rebuild(
    fake_provider: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(CACHE_ENV, str(tmp_path / "cache.db"))
    session = WebRouterTools()
    assert session.router.cache is not None
    store = session.router.cache.cache_store
    session.rebuild()
    await session.aclose()

    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        await store.get_many(["k"])


def test_a_hits_age_is_rounded_for_the_model() -> None:
    page = ExtractedDocument(url="https://example.com/a", cache=CacheInfo(status="hit", age_s=1.23456))

    assert cache_fields(page) == {"cache": {"status": "hit", "age_s": 1.23}}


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
