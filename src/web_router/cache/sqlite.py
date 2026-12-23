""":class:`SqliteCacheStore` and :class:`AsyncSqliteCacheStore`: a cache in one file, for the command line, the
MCP server and self-hosting on one machine. Standard library only.

SQLite expires nothing on its own, and a crawl or a large extract run can fill a disk long before entries expire,
so the store bounds itself:

- **Size cap**: when the pages the database uses pass ``max_bytes``, it deletes the least recently read entries
  until it uses 90% of it, then hands the freed pages back to the file system. The pages are what the file
  holds, so the cap covers row and index overhead, not only the entries. SQLite's write-ahead log, the ``-wal``
  file beside it, is extra: it is trimmed to 4 MB, or a tenth of the cap when that is less, by the write after one
  that passed it.
- **Expiry**: expired rows are deleted in batches when the store opens and every 100 writes; reads skip them.
- **Large entries**: one over ``max_entry_bytes`` compressed, or one the cap cannot hold, is refused with
  :class:`~web_router.exceptions_cache.CacheEntryTooLargeError`.
- **Disk space**: the file is created with incremental auto-vacuum, run after each sweep and eviction.

Entries are zlib-compressed JSON. The file holds every query and page the cache stored, so a new file is created
readable by its owner alone, and so is a folder the store makes for it; a file or folder that exists keeps its mode.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from collections.abc import Callable
from typing import Any

from web_router.cache._codec import checked_ttl, decode, encode, positive_bytes
from web_router.cache._sqlite_bounds import evict, shrink, sweep, used_bytes, vacuum
from web_router.cache._sqlite_db import (
    BUSY_TIMEOUT,
    DELETE,
    SELECT,
    TOUCH,
    UPSERT,
    chunks,
    connected,
    resolved,
    transaction,
)
from web_router.cache._sqlite_db import busy as _busy
from web_router.constants_cache import (
    CACHE_EVICT_TO,
    CACHE_LOGGER,
    CACHE_MAX_ENTRY_BYTES,
    CACHE_SQLITE_BUSY_TIMEOUT_S,
    CACHE_SQLITE_MEMORY,
    CACHE_SWEEP_EVERY,
    SQLITE_CACHE_MAX_BYTES,
    SQLITE_CACHE_MIN_BYTES,
)
from web_router.constants_cache_messages import MSG_CACHE_SQLITE_TOO_SMALL, MSG_CACHE_UNMARKED
from web_router.exceptions import ConfigurationError
from web_router.exceptions_cache import CacheEntryTooLargeError
from web_router.types_cache import CacheEntry

logger = logging.getLogger(CACHE_LOGGER)


class SqliteCacheStore:
    """A :class:`~web_router.cache.CacheStore` in one SQLite file, bounded by ``max_bytes`` on disk.

    Safe to share across threads; several processes may open the same file. ``path`` may start with ``~``, and
    its folder is created if missing.
    """

    def __init__(
        self,
        path: str | os.PathLike[str],
        *,
        max_bytes: int = SQLITE_CACHE_MAX_BYTES,
        max_entry_bytes: int = CACHE_MAX_ENTRY_BYTES,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.max_bytes = positive_bytes("max_bytes", max_bytes)
        if self.max_bytes < SQLITE_CACHE_MIN_BYTES:
            # The empty schema alone takes tens of kilobytes, so a smaller cap would evict every entry it is given.
            raise ConfigurationError(MSG_CACHE_SQLITE_TOO_SMALL.format(value=max_bytes, floor=SQLITE_CACHE_MIN_BYTES))
        self.max_entry_bytes = positive_bytes("max_entry_bytes", max_entry_bytes)
        self.path = resolved(path)
        self._clock = clock
        self._writes = 0
        self._lock = threading.Lock()
        # Reads have their own connection and lock, so none waits for a write or an eviction on another thread. A
        # database in memory belongs to one connection, so there they share.
        shared = self.path == CACHE_SQLITE_MEMORY
        self._read_lock = self._lock if shared else threading.Lock()
        self._db = self._reader = connected(self.path, self.max_bytes)
        try:
            if not shared:
                self._reader = connected(self.path, self.max_bytes)
            with self._lock:
                sweep(self._db, self._clock())
                shrink(self._db, self.max_bytes)
        except BaseException:
            self.close()
            raise

    @property
    def size_bytes(self) -> int:
        """The bytes the database's pages in use take: what the file holds, less the pages it has freed."""
        with self._lock:
            return used_bytes(self._db)

    def get_many(self, keys: list[str]) -> list[CacheEntry[Any] | None]:
        now = self._clock()
        found: dict[str, bytes] = {}
        with self._read_lock:
            for chunk in chunks(list(dict.fromkeys(keys))):
                marks = ",".join("?" * len(chunk))
                found.update(self._reader.execute(SELECT.format(marks=marks), (now, *chunk)).fetchall())
            if found:
                self._touch(list(found), now)
        return [decode(found[key]) if key in found else None for key in keys]

    def set(self, key: str, entry: CacheEntry[Any], ttl_s: float) -> None:
        now = self._clock()
        expires_at = now + checked_ttl(ttl_s)
        target = int(self.max_bytes * CACHE_EVICT_TO)
        blob = encode(entry, min(self.max_entry_bytes, target))
        with self._lock:
            self._writes += 1
            if self._writes % CACHE_SWEEP_EVERY == 0:
                sweep(self._db, now)
            with transaction(self._db):
                self._db.execute(UPSERT, (key, blob, len(blob), expires_at, now))
                evicts = used_bytes(self._db) > self.max_bytes
                if evicts and (over := evict(self._db, target, keep=key)):
                    # Alone it is still over: raising rolls back, so the entries evicted for it stay.
                    raise CacheEntryTooLargeError(len(blob), max(0, len(blob) - over))
            if evicts:
                vacuum(self._db)

    def delete(self, keys: list[str]) -> None:
        with self._lock:
            for chunk in chunks(keys):
                self._db.execute(DELETE.format(marks=",".join("?" * len(chunk))), chunk)

    def close(self) -> None:
        """Close the file; the entries stay in it for the next store that opens it."""
        with self._read_lock:
            self._reader.close()
        with self._lock:
            self._db.close()

    def _touch(self, keys: list[str], now: float) -> None:
        """Mark ``keys`` read now, or leave them as they are when another thread or process is writing: a read
        never waits or fails for it."""
        import sqlite3

        self._reader.execute(BUSY_TIMEOUT.format(milliseconds=0))
        try:
            for chunk in chunks(keys):
                self._reader.execute(TOUCH.format(marks=",".join("?" * len(chunk))), (now, now, *chunk))
        except sqlite3.OperationalError as exc:
            if not _busy(exc):
                logger.warning(MSG_CACHE_UNMARKED, exc.sqlite_errorname)
        finally:
            self._reader.execute(BUSY_TIMEOUT.format(milliseconds=int(CACHE_SQLITE_BUSY_TIMEOUT_S * 1000)))


class AsyncSqliteCacheStore:
    """:class:`SqliteCacheStore` for :class:`~web_router.AsyncWebRouter`: each call runs on a worker thread, so a
    write that is cancelled may still finish. Building one opens the file, sweeps it and brings it under its cap on
    the calling thread: build it before the event loop is busy."""

    def __init__(
        self,
        path: str | os.PathLike[str],
        *,
        max_bytes: int = SQLITE_CACHE_MAX_BYTES,
        max_entry_bytes: int = CACHE_MAX_ENTRY_BYTES,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.sync = SqliteCacheStore(path, max_bytes=max_bytes, max_entry_bytes=max_entry_bytes, clock=clock)

    async def get_many(self, keys: list[str]) -> list[CacheEntry[Any] | None]:
        return await asyncio.to_thread(self.sync.get_many, keys)

    async def set(self, key: str, entry: CacheEntry[Any], ttl_s: float) -> None:
        await asyncio.to_thread(self.sync.set, key, entry, ttl_s)

    async def delete(self, keys: list[str]) -> None:
        await asyncio.to_thread(self.sync.delete, keys)

    async def aclose(self) -> None:
        """Close the file; the entries stay in it."""
        await asyncio.to_thread(self.sync.close)
