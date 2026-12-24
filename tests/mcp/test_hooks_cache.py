"""An MCP server with policy hooks neither reads nor writes its router's response cache."""

from __future__ import annotations

from typing import Any

import pytest

from tests.hook_helpers import Refuser
from tests.mcp.conftest import FAKE
from web_router.cache import AsyncMemoryCacheStore, Cache
from web_router.client import AsyncWebRouter
from web_router.mcp.server import call_tool
from web_router.mcp.tools import WebRouterTools

BYPASS = {"status": "bypass", "reason": "governance"}


@pytest.fixture
def store(fake_provider: Any) -> AsyncMemoryCacheStore:
    return AsyncMemoryCacheStore()


async def _search(store: AsyncMemoryCacheStore, query: str = "q") -> Any:
    async with AsyncWebRouter(FAKE, cache=Cache(store)) as router:
        result = await call_tool(WebRouterTools(router), "search", {"query": query})
    assert not result.is_error, result.content[0].text
    return result.structured_content["cache"]


def _hooked(monkeypatch: pytest.MonkeyPatch, *hooks: Any) -> None:
    monkeypatch.setattr("web_router.mcp.hooks.configured_hooks", lambda: hooks)


async def test_a_stored_answer_is_not_served_by_a_server_with_hooks(
    store: AsyncMemoryCacheStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert await _search(store) == {"status": "miss"}
    hook = Refuser()
    _hooked(monkeypatch, hook)

    assert await _search(store) == BYPASS
    assert [call.data.get("provider") for call in hook.calls if call.method == "search"][-1] == "fake"  # went live


async def test_a_server_with_hooks_leaves_nothing_in_a_shared_store(
    store: AsyncMemoryCacheStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hooked(monkeypatch, Refuser())
    assert await _search(store) == BYPASS
    _hooked(monkeypatch)

    assert await _search(store) == {"status": "miss"}
    assert (await _search(store))["status"] == "hit"  # a server without hooks still caches
