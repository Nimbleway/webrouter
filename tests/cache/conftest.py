"""Fixtures for the cache tests: every built-in store, a router with a cache, sync or async, and ``auto``'s members."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tests.cache._routers import PDF, A, Build, reads
from tests.cache._stores import ASYNC_STORES, SYNC_STORES, Clock
from web_router import AsyncWebRouter, WebRouter
from web_router.cache import AsyncMemoryCacheStore, Cache, MemoryCacheStore
from web_router.registry import register_extract_provider, unregister_extract_provider


@pytest.fixture(params=sorted(SYNC_STORES))
def store(request: pytest.FixtureRequest, tmp_path: Path) -> Any:
    return SYNC_STORES[request.param](tmp_path, Clock())


@pytest.fixture(params=sorted(ASYNC_STORES))
def async_store(request: pytest.FixtureRequest, tmp_path: Path) -> Any:
    return ASYNC_STORES[request.param](tmp_path, Clock())


@pytest.fixture(params=[False, True], ids=["sync", "async"])
def build(request: pytest.FixtureRequest) -> Build:
    """A router over a :class:`Cache` in memory, sync or async."""

    def _build(provider: str, *, router: dict[str, Any] | None = None, **cache: Any) -> Any:
        if request.param:
            return AsyncWebRouter(provider, cache=Cache(AsyncMemoryCacheStore(), **cache), **(router or {}))
        return WebRouter(provider, cache=Cache(MemoryCacheStore(), **cache), **(router or {}))

    return _build


@pytest.fixture
def members() -> Iterator[None]:
    made = {"first": reads("first", A), "second": reads("second"), "parser": reads("parser", PDF)}
    for name, member in made.items():
        register_extract_provider(name, member)
    yield
    for name in made:
        unregister_extract_provider(name)
