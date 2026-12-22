""":class:`MemoryCacheStore` and :class:`AsyncMemoryCacheStore`: a bounded store in this process, for tests,
notebooks and one-process tools. Entries live as long as the store does.

The bound is the same as :class:`~web_router.cache.SqliteCacheStore`'s: past ``max_bytes`` the store drops the
least recently read entries until it holds 90% of it, counted in compressed bytes, and an entry over
``max_entry_bytes``, or over that 90%, is refused. Each entry is kept compressed, so a caller changing a model
it was handed back never changes what the next caller reads.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any, NamedTuple

from web_router.cache._codec import checked_ttl, decode_many, encode, positive_bytes
from web_router.constants_cache import (
    CACHE_EVICT_TO,
    CACHE_MAX_ENTRY_BYTES,
    CACHE_SWEEP_EVERY,
    MEMORY_CACHE_MAX_BYTES,
)
from web_router.types_cache import CacheEntry


class _Slot(NamedTuple):
    blob: bytes
    expires_at: float


class MemoryCacheStore:
    """A :class:`~web_router.cache.CacheStore` in this process's memory, bounded by ``max_bytes``.

    Safe to share across threads. It also implements :class:`~web_router.cache.CacheClaims`.
    """

    def __init__(
        self,
        max_bytes: int = MEMORY_CACHE_MAX_BYTES,
        *,
        max_entry_bytes: int = CACHE_MAX_ENTRY_BYTES,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.max_bytes = positive_bytes("max_bytes", max_bytes)
        self.max_entry_bytes = positive_bytes("max_entry_bytes", max_entry_bytes)
        self._clock = clock
        # Ordered from least to most recently read: a read or a write moves an entry to the end.
        self._slots: OrderedDict[str, _Slot] = OrderedDict()
        self._claims: dict[str, float] = {}
        self._bytes = 0
        self._writes = 0
        self._claimed = 0
        self._lock = threading.Lock()

    @property
    def size_bytes(self) -> int:
        """The compressed bytes held now."""
        return self._bytes

    def get_many(self, keys: list[str]) -> list[CacheEntry[Any] | None]:
        return decode_many(self._blobs(keys))

    def set(self, key: str, entry: CacheEntry[Any], ttl_s: float) -> None:
        self._put(key, self._slot(entry, ttl_s))

    def delete(self, keys: list[str]) -> None:
        with self._lock:
            for key in keys:
                self._drop(key)

    def claim(self, key: str, ttl_s: float) -> bool:
        now = self._clock()
        with self._lock:
            if self._claims.get(key, 0.0) > now:
                return False
            self._claims[key] = now + checked_ttl(ttl_s)
            self._claimed += 1
            if self._claimed % CACHE_SWEEP_EVERY == 0:
                self._claims = {key: until for key, until in self._claims.items() if until > now}
            return True

    def close(self) -> None:
        """Drop every entry."""
        with self._lock:
            self._slots.clear()
            self._claims.clear()
            self._bytes = 0

    def _slot(self, entry: CacheEntry[Any], ttl_s: float) -> _Slot:
        expires_at = self._clock() + checked_ttl(ttl_s)
        # An entry over the eviction target would evict every other one, then itself.
        return _Slot(encode(entry, min(self.max_entry_bytes, int(self.max_bytes * CACHE_EVICT_TO))), expires_at)

    def _put(self, key: str, slot: _Slot) -> None:
        with self._lock:
            self._drop(key)
            self._slots[key] = slot
            self._bytes += len(slot.blob)
            self._writes += 1
            if self._writes % CACHE_SWEEP_EVERY == 0:
                self._sweep(self._clock())
            if self._bytes > self.max_bytes:
                self._evict()

    def _blobs(self, keys: list[str]) -> list[bytes | None]:
        now = self._clock()
        with self._lock:
            return [self._read(key, now) for key in keys]

    def _read(self, key: str, now: float) -> bytes | None:
        slot = self._slots.get(key)
        if slot is None:
            return None
        if slot.expires_at <= now:
            self._drop(key)
            return None
        self._slots.move_to_end(key)
        return slot.blob

    def _drop(self, key: str) -> None:
        slot = self._slots.pop(key, None)
        if slot is not None:
            self._bytes -= len(slot.blob)

    def _sweep(self, now: float) -> None:
        for key in [key for key, slot in self._slots.items() if slot.expires_at <= now]:
            self._drop(key)

    def _evict(self) -> None:
        target = self.max_bytes * CACHE_EVICT_TO
        while self._slots and self._bytes > target:
            _, slot = self._slots.popitem(last=False)
            self._bytes -= len(slot.blob)


class AsyncMemoryCacheStore:
    """:class:`MemoryCacheStore` for :class:`~web_router.AsyncWebRouter`: entries are compressed and parsed on a
    worker thread, since a large page would hold up the event loop; a miss costs no thread."""

    def __init__(
        self,
        max_bytes: int = MEMORY_CACHE_MAX_BYTES,
        *,
        max_entry_bytes: int = CACHE_MAX_ENTRY_BYTES,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.sync = MemoryCacheStore(max_bytes, max_entry_bytes=max_entry_bytes, clock=clock)

    async def get_many(self, keys: list[str]) -> list[CacheEntry[Any] | None]:
        blobs = self.sync._blobs(keys)
        if not any(blobs):
            return [None] * len(keys)
        return await asyncio.to_thread(decode_many, blobs)

    async def set(self, key: str, entry: CacheEntry[Any], ttl_s: float) -> None:
        # Stored back on the loop, so a set that is cancelled never writes after a later delete.
        self.sync._put(key, await asyncio.to_thread(self.sync._slot, entry, ttl_s))

    async def delete(self, keys: list[str]) -> None:
        self.sync.delete(keys)

    async def claim(self, key: str, ttl_s: float) -> bool:
        return self.sync.claim(key, ttl_s)

    async def aclose(self) -> None:
        """Drop every entry."""
        self.sync.close()
