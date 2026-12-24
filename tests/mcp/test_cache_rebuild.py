"""The MCP server's cache when ``load_env`` rebuilds its router: kept, never turned on by a file, closed at the end."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest

from tests.mcp.conftest import ok_on
from web_router import AsyncWebRouter
from web_router.cache import AsyncMemoryCacheStore
from web_router.constants import MCP_TOOL_LOAD_ENV, MCP_TOOL_SEARCH
from web_router.constants_cache import CACHE_ENV
from web_router.exceptions import ConfigurationError
from web_router.mcp.tools import WebRouterTools

FAKE = "fake"


@pytest.fixture
def env_file(isolated_home: Path) -> Path:
    path = isolated_home / "keys.env"
    path.write_text(f"TAVILY_API_KEY=k\n{CACHE_ENV}=memory\n")
    return path


async def test_a_loaded_env_file_never_turns_a_cache_on(tools: WebRouterTools, env_file: Path) -> None:
    before = tools.router
    loaded = await ok_on(tools, MCP_TOOL_LOAD_ENV, path=str(env_file))

    assert loaded["loaded"] == ["TAVILY_API_KEY"]
    assert tools.router is not before and tools.router.cache is None


async def test_loading_keys_keeps_the_cache_and_what_it_holds(fake_provider: Any, env_file: Path) -> None:
    cached = WebRouterTools(AsyncWebRouter(FAKE, cache=AsyncMemoryCacheStore()))
    await ok_on(cached, MCP_TOOL_SEARCH, query="hello", provider=FAKE)
    before, cache = cached.router, cached.router.cache
    await ok_on(cached, MCP_TOOL_LOAD_ENV, path=str(env_file))
    again = await ok_on(cached, MCP_TOOL_SEARCH, query="hello", provider=FAKE)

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
