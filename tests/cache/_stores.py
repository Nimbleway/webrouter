"""Entries to store, a clock to move, a Redis stand-in, and a factory per built-in store, for the cache tests."""

from __future__ import annotations

import os
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from web_router import ExtractedDocument, SearchResponse, SearchResult
from web_router.cache import (
    AsyncMemoryCacheStore,
    AsyncRedisCacheStore,
    AsyncSqliteCacheStore,
    Cache,
    CacheEntry,
    ExtractCacheEntry,
    MemoryCacheStore,
    RedisCacheStore,
    SearchCacheEntry,
    SqliteCacheStore,
)

FETCHED = datetime(2026, 12, 4, 13, 52, 10, tzinfo=UTC)


class Clock:
    def __init__(self, now: float = 1_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def search_entry(query: str = "nvidia q3 earnings", results: int = 2) -> SearchCacheEntry:
    response = SearchResponse(
        provider="brave",
        query=query,
        results=[SearchResult(url=f"https://example.com/{n}", title=f"result {n}") for n in range(results)],
    )
    return SearchCacheEntry(vendor="brave", fetched_at=FETCHED, requested=results, payload=response)


def page_entry(size: int = 0, url: str = "https://example.com/") -> ExtractCacheEntry:
    # Random bytes as hex compress to about half, so `size` sets the stored size roughly.
    document = ExtractedDocument(url=url, content=os.urandom(size).hex(), format="markdown")
    return ExtractCacheEntry(vendor="jina", fetched_at=FETCHED, payload=document)


def foreign_entry() -> CacheEntry[Any]:
    return CacheEntry[Any](tool="serp.google", vendor="nimble", fetched_at=FETCHED, payload={"organic": [1, 2]})


class FakeRedis:
    """The three commands the Redis store sends, with expiry read off a clock in milliseconds."""

    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.data: dict[str, tuple[bytes, float]] = {}
        self.calls: list[tuple[str, Any]] = []
        self.closed = False

    def _run_live(self, key: str) -> bytes | None:
        value = self.data.get(key)
        return value[0] if value and value[1] > self.clock() * 1000 else None

    def mget(self, keys: list[str]) -> list[bytes | None]:
        self.calls.append(("mget", keys))
        assert keys, "a real server refuses an MGET with no keys"
        return [self._run_live(key) for key in keys]

    def set(self, key: str, value: bytes, *, px: int) -> bool:
        self.calls.append(("set", (key, px)))
        assert px > 0, "a real server refuses a time to live of zero"
        self.data[key] = (value, self.clock() * 1000 + px)
        return True

    def delete(self, *keys: str) -> int:
        self.calls.append(("delete", keys))
        return sum(self.data.pop(key, None) is not None for key in keys)

    def close(self) -> None:
        self.closed = True


class FakeAsyncRedis:
    def __init__(self, clock: Clock) -> None:
        self.sync = FakeRedis(clock)

    async def mget(self, keys: list[str]) -> list[bytes | None]:
        return self.sync.mget(keys)

    async def set(self, key: str, value: bytes, *, px: int) -> bool:
        return self.sync.set(key, value, px=px)

    async def delete(self, *keys: str) -> int:
        return self.sync.delete(*keys)

    async def aclose(self) -> None:
        self.sync.closed = True


StoreFactory = Callable[[Path, Clock], Any]

SYNC_STORES: dict[str, StoreFactory] = {
    "memory": lambda _, clock: MemoryCacheStore(clock=clock),
    "sqlite": lambda tmp, clock: SqliteCacheStore(tmp / "cache.db", clock=clock),
    "redis": lambda _, clock: RedisCacheStore(client=FakeRedis(clock)),
}
ASYNC_STORES: dict[str, StoreFactory] = {
    "memory": lambda _, clock: AsyncMemoryCacheStore(clock=clock),
    "sqlite": lambda tmp, clock: AsyncSqliteCacheStore(tmp / "cache.db", clock=clock),
    "redis": lambda _, clock: AsyncRedisCacheStore(client=FakeAsyncRedis(clock)),
}


def response(vendor: str, results: int = 1) -> SearchResponse:
    found = [SearchResult(url=f"https://example.com/{n}") for n in range(results)]
    return SearchResponse(provider=vendor, query="nvidia q3 earnings", results=found)


def cache_of(**kwargs: Any) -> tuple[Cache, Clock]:
    clock = Clock()
    return Cache(MemoryCacheStore(clock=clock), clock=clock, **kwargs), clock
