"""Fixtures for the router cache tests: a router with a cache, sync or async, and ``auto``'s members."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from tests.cache._routers import PDF, A, Build, reads
from web_router import AsyncWebRouter, WebRouter
from web_router.cache import AsyncMemoryCacheStore, Cache, MemoryCacheStore
from web_router.registry import register_extract_provider, unregister_extract_provider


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
