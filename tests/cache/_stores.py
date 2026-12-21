"""Entries to store, a clock to move, and a Redis stand-in, shared by the cache store tests."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from typing import Any

from web_router import ExtractedDocument, SearchResponse, SearchResult
from web_router.cache import CacheEntry, ExtractCacheEntry, SearchCacheEntry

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
    return SearchCacheEntry(provider="brave", fetched_at=FETCHED, requested=results, payload=response)


def page_entry(size: int = 0, url: str = "https://example.com/") -> ExtractCacheEntry:
    # Random bytes as hex compress to about half, so `size` sets the stored size roughly.
    document = ExtractedDocument(url=url, content=os.urandom(size).hex(), format="markdown")
    return ExtractCacheEntry(provider="jina", fetched_at=FETCHED, payload=document)


def foreign_entry() -> CacheEntry[Any]:
    return CacheEntry[Any](method="serp.google", provider="nimble", fetched_at=FETCHED, payload={"organic": [1, 2]})


class FakeRedis:
    """The four commands the Redis store sends, with expiry read off a clock in milliseconds."""

    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.data: dict[str, tuple[bytes, float]] = {}
        self.calls: list[tuple[str, Any]] = []
        self.closed = False

    def _live(self, key: str) -> bytes | None:
        value = self.data.get(key)
        return value[0] if value and value[1] > self.clock() * 1000 else None

    def mget(self, keys: list[str]) -> list[bytes | None]:
        self.calls.append(("mget", keys))
        return [self._live(key) for key in keys]

    def set(self, key: str, value: bytes, *, px: int, nx: bool = False) -> bool | None:
        self.calls.append(("set", (key, px, nx)))
        if nx and self._live(key) is not None:
            return None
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

    async def set(self, key: str, value: bytes, *, px: int, nx: bool = False) -> bool | None:
        return self.sync.set(key, value, px=px, nx=nx)

    async def delete(self, *keys: str) -> int:
        return self.sync.delete(*keys)

    async def aclose(self) -> None:
        self.sync.closed = True
