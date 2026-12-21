""":class:`SqliteCacheStore` and :class:`AsyncSqliteCacheStore`: a cache in one file, for the command line, the
MCP server and self-hosting on one machine. Standard library only.

SQLite expires nothing on its own, and a crawl or a large extract run can fill a disk long before entries expire,
so the store bounds itself:

- **Size cap**: when the pages the database uses pass ``max_bytes``, it deletes the least recently read entries
  until it uses 90% of it, then hands the freed pages back to the file system. The pages are what the file
  holds, so the cap covers row and index overhead, not only the entries.
- **Expiry**: expired rows are deleted in batches when the store opens and every 100 writes; reads skip them.
- **Large entries**: one over ``max_entry_bytes`` compressed is refused with
  :class:`~web_router.exceptions_cache.CacheEntryTooLargeError`.
- **Disk space**: the file is created with incremental auto-vacuum, run after each sweep and eviction.

Entries are zlib-compressed JSON. The file holds every query and page the cache stored, so a new file is created
readable by its owner alone, and so is a folder the store makes for it; a file or folder that exists keeps its mode.
"""

from __future__ import annotations

import asyncio
import os
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

from web_router.cache._codec import checked_ttl, decode, encode, positive_bytes
from web_router.constants_cache import (
    CACHE_EVICT_TO,
    CACHE_MAX_ENTRY_BYTES,
    CACHE_SQLITE_BUSY_TIMEOUT_S,
    CACHE_SQLITE_FILE_MODE,
    CACHE_SQLITE_FOLDER_MODE,
    CACHE_SQLITE_MEMORY,
    CACHE_SQLITE_OPEN_RETRY_S,
    CACHE_SWEEP_BATCH,
    CACHE_SWEEP_EVERY,
    MSG_CACHE_SQLITE_TOO_SMALL,
    SQLITE_CACHE_MAX_BYTES,
    SQLITE_CACHE_MIN_BYTES,
)
from web_router.exceptions import ConfigurationError
from web_router.types_cache import CacheEntry

if TYPE_CHECKING:
    import sqlite3

# auto_vacuum takes effect only before the first table exists, and on a file another process is creating it must
# still come before WAL: so it is always sent first, and is a no-op on a file that already has its tables.
_PRAGMAS = ("PRAGMA auto_vacuum = INCREMENTAL", "PRAGMA journal_mode = WAL")
_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS entries ("
    "key TEXT PRIMARY KEY, entry BLOB NOT NULL, size INTEGER NOT NULL, "
    "expires_at REAL NOT NULL, last_read_at REAL NOT NULL)",
    "CREATE INDEX IF NOT EXISTS entries_expires_at ON entries (expires_at)",
    "CREATE INDEX IF NOT EXISTS entries_last_read_at ON entries (last_read_at)",
)
_UPSERT = (
    "INSERT INTO entries (key, entry, size, expires_at, last_read_at) VALUES (?, ?, ?, ?, ?) "
    "ON CONFLICT (key) DO UPDATE SET entry = excluded.entry, size = excluded.size, "
    "expires_at = excluded.expires_at, last_read_at = excluded.last_read_at"
)
_SELECT = "SELECT key, entry FROM entries WHERE expires_at > ? AND key IN ({marks})"
_TOUCH = "UPDATE entries SET last_read_at = ? WHERE key IN ({marks})"
_DELETE = "DELETE FROM entries WHERE key IN ({marks})"
_SWEEP = "DELETE FROM entries WHERE key IN (SELECT key FROM entries WHERE expires_at <= ? LIMIT ?)"
_OLDEST = "SELECT key, size FROM entries ORDER BY last_read_at LIMIT ?"
_USED_PAGES = (
    "SELECT (SELECT page_count FROM pragma_page_count()) - (SELECT freelist_count FROM pragma_freelist_count())"
)
_PAGE_SIZE = "PRAGMA page_size"
_VACUUM = "PRAGMA incremental_vacuum"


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
        self.path = _resolved(path)
        self._clock = clock
        self._writes = 0
        self._lock = threading.Lock()
        self._db = _connect(self.path)
        self._page_size: int = self._db.execute(_PAGE_SIZE).fetchone()[0]
        with self._lock:
            self._sweep(self._clock())

    @property
    def size_bytes(self) -> int:
        """The bytes the database's pages in use take: what the file holds, less the pages it has freed."""
        with self._lock:
            return self._used_bytes()

    def get_many(self, keys: list[str]) -> list[CacheEntry[Any] | None]:
        now = self._clock()
        found: dict[str, bytes] = {}
        with self._lock:
            for chunk in _chunks(list(dict.fromkeys(keys))):
                marks = ",".join("?" * len(chunk))
                found.update(self._db.execute(_SELECT.format(marks=marks), (now, *chunk)).fetchall())
            for chunk in _chunks(list(found)):
                self._db.execute(_TOUCH.format(marks=",".join("?" * len(chunk))), (now, *chunk))
        return [decode(found[key]) if key in found else None for key in keys]

    def set(self, key: str, entry: CacheEntry[Any], ttl_s: float) -> None:
        now = self._clock()
        expires_at = now + checked_ttl(ttl_s)
        blob = encode(entry, self.max_entry_bytes)
        with self._lock:
            self._db.execute(_UPSERT, (key, blob, len(blob), expires_at, now))
            self._writes += 1
            if self._writes % CACHE_SWEEP_EVERY == 0:
                self._sweep(now)
            if self._used_bytes() > self.max_bytes:
                self._evict()

    def delete(self, keys: list[str]) -> None:
        with self._lock:
            for chunk in _chunks(keys):
                self._db.execute(_DELETE.format(marks=",".join("?" * len(chunk))), chunk)

    def close(self) -> None:
        """Close the file; the entries stay in it for the next store that opens it."""
        with self._lock:
            self._db.close()

    def _vacuum(self) -> None:
        # The pragma frees one page per step. Python 3.11's cursor steps a pragma once when its rows have no
        # columns, whatever is read from it; executescript runs a statement to the end on every version.
        self._db.executescript(_VACUUM)

    def _used_bytes(self) -> int:
        pages: int = self._db.execute(_USED_PAGES).fetchone()[0]
        return pages * self._page_size

    def _sweep(self, now: float) -> None:
        """Delete expired rows a batch at a time, then hand the freed pages back."""
        deleted = 0
        while (count := self._db.execute(_SWEEP, (now, CACHE_SWEEP_BATCH)).rowcount) > 0:
            deleted += count
            if count < CACHE_SWEEP_BATCH:
                break
        if deleted:
            self._vacuum()

    def _evict(self) -> None:
        target = self.max_bytes * CACHE_EVICT_TO
        while (used := self._used_bytes()) > target:
            oldest = self._db.execute(_OLDEST, (CACHE_SWEEP_BATCH,)).fetchall()
            if not oldest:
                break
            # Entries are only part of a page's bytes, so this may free too little; the loop measures again.
            victims, freed = [], 0
            for key, size in oldest:
                victims.append(key)
                freed += size
                if freed >= used - target:
                    break
            self._db.execute(_DELETE.format(marks=",".join("?" * len(victims))), victims)
        self._vacuum()


class AsyncSqliteCacheStore:
    """:class:`SqliteCacheStore` for :class:`~web_router.AsyncWebRouter`: each call runs on a worker thread."""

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


def _resolved(path: str | os.PathLike[str]) -> str:
    if os.fspath(path) == CACHE_SQLITE_MEMORY:
        return CACHE_SQLITE_MEMORY
    resolved = Path(path).expanduser()
    # The file holds every query and page stored: a folder made here, and the file, are the owner's alone.
    # SQLite gives the -wal and -shm files it creates the database file's mode.
    resolved.parent.mkdir(mode=CACHE_SQLITE_FOLDER_MODE, parents=True, exist_ok=True)
    os.close(os.open(resolved, os.O_CREAT | os.O_RDWR, CACHE_SQLITE_FILE_MODE))
    return str(resolved)


def _connect(path: str) -> sqlite3.Connection:
    """The open file, its pragmas and schema set, waiting out another process setting up the same new file."""
    import sqlite3  # here, so a Python built without SQLite can still import the package

    db = sqlite3.connect(path, timeout=CACHE_SQLITE_BUSY_TIMEOUT_S, isolation_level=None, check_same_thread=False)
    # Switching to WAL does not wait on the busy timeout, so two processes opening a new file together can see
    # "database is locked" at once: retry until the same timeout has passed.
    deadline = time.monotonic() + CACHE_SQLITE_BUSY_TIMEOUT_S
    while True:
        try:
            for statement in (*_PRAGMAS, *_SCHEMA):
                db.execute(statement)
            return db
        except sqlite3.OperationalError as exc:
            busy = exc.sqlite_errorcode in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
            if not busy or time.monotonic() >= deadline:
                db.close()
                raise
            time.sleep(CACHE_SQLITE_OPEN_RETRY_S)


def _chunks(keys: list[str]) -> Iterator[list[str]]:
    for start in range(0, len(keys), CACHE_SWEEP_BATCH):
        yield keys[start : start + CACHE_SWEEP_BATCH]
