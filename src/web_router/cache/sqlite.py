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
import contextlib
import logging
import os
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

from web_router.cache._codec import checked_ttl, decode, encode, positive_bytes
from web_router.constants_cache import (
    CACHE_EVICT_TO,
    CACHE_LOGGER,
    CACHE_MAX_ENTRY_BYTES,
    CACHE_SQLITE_BUSY_TIMEOUT_S,
    CACHE_SQLITE_FILE_MODE,
    CACHE_SQLITE_FOLDER_MODE,
    CACHE_SQLITE_MEMORY,
    CACHE_SQLITE_OPEN_RETRY_S,
    CACHE_SQLITE_WAL_BYTES,
    CACHE_SWEEP_BATCH,
    CACHE_SWEEP_EVERY,
    MSG_CACHE_SQLITE_TOO_SMALL,
    MSG_CACHE_UNMARKED,
    SQLITE_CACHE_MAX_BYTES,
    SQLITE_CACHE_MIN_BYTES,
)
from web_router.exceptions import ConfigurationError
from web_router.exceptions_cache import CacheEntryTooLargeError
from web_router.types_cache import CacheEntry

if TYPE_CHECKING:
    import sqlite3

logger = logging.getLogger(CACHE_LOGGER)

# auto_vacuum takes effect only before the first table exists, and on a file another process is creating it must
# still come before WAL: so it is always sent first, and is a no-op on a file that already has its tables.
# NORMAL: in WAL mode a power cut may lose the last writes but never damages the file,
# and only a checkpoint waits on the disk.
_PRAGMAS = ("PRAGMA auto_vacuum = INCREMENTAL", "PRAGMA journal_mode = WAL", "PRAGMA synchronous = NORMAL")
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
# Never backwards: another process may have written the entry again since it was read.
_TOUCH = "UPDATE entries SET last_read_at = ? WHERE last_read_at < ? AND key IN ({marks})"
_DELETE = "DELETE FROM entries WHERE key IN ({marks})"
_SWEEP = "DELETE FROM entries WHERE key IN (SELECT key FROM entries WHERE expires_at <= ? LIMIT ?)"
_OLDEST = "SELECT key, size FROM entries WHERE key IS NOT ? ORDER BY last_read_at LIMIT ?"
_USED_PAGES = (
    "SELECT (SELECT page_count FROM pragma_page_count()) - (SELECT freelist_count FROM pragma_freelist_count())"
)
_PAGE_SIZE = "PRAGMA page_size"
_VACUUM = "PRAGMA incremental_vacuum"
_WAL_LIMIT = "PRAGMA journal_size_limit = {size}"
_WAL_CHECKPOINT = "PRAGMA wal_autocheckpoint = {pages}"
_BUSY_TIMEOUT = "PRAGMA busy_timeout = {milliseconds}"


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
        self._db = self._connected()
        self._page_size: int = self._db.execute(_PAGE_SIZE).fetchone()[0]
        # Reads have their own connection and lock, so none waits for a write or an eviction on another thread. A
        # database in memory belongs to one connection, so there they share.
        shared = self.path == CACHE_SQLITE_MEMORY
        self._reader = self._db if shared else self._connected()
        self._read_lock = self._lock if shared else threading.Lock()
        with self._lock:
            self._sweep(self._clock())
            self._shrink()

    @property
    def size_bytes(self) -> int:
        """The bytes the database's pages in use take: what the file holds, less the pages it has freed."""
        with self._lock:
            return self._used_bytes()

    def get_many(self, keys: list[str]) -> list[CacheEntry[Any] | None]:
        now = self._clock()
        found: dict[str, bytes] = {}
        with self._read_lock:
            for chunk in _chunks(list(dict.fromkeys(keys))):
                marks = ",".join("?" * len(chunk))
                found.update(self._reader.execute(_SELECT.format(marks=marks), (now, *chunk)).fetchall())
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
                self._sweep(now)
            with self._transaction():
                self._db.execute(_UPSERT, (key, blob, len(blob), expires_at, now))
                evicts = self._used_bytes() > self.max_bytes
                while evicts and (used := self._used_bytes()) > target:
                    if not self._evict_batch(used - target, keep=key):
                        # Alone it is still over: raising rolls back, so the entries evicted for it stay.
                        raise CacheEntryTooLargeError(len(blob), max(0, target - (used - len(blob))))
            if evicts:
                self._vacuum()

    def delete(self, keys: list[str]) -> None:
        with self._lock:
            for chunk in _chunks(keys):
                self._db.execute(_DELETE.format(marks=",".join("?" * len(chunk))), chunk)

    def close(self) -> None:
        """Close the file; the entries stay in it for the next store that opens it."""
        with self._read_lock:
            self._reader.close()
        with self._lock:
            self._db.close()

    def _connected(self) -> sqlite3.Connection:
        db = _connect(self.path)
        wal = min(CACHE_SQLITE_WAL_BYTES, self.max_bytes // 10)
        db.execute(_WAL_LIMIT.format(size=wal))
        db.execute(_WAL_CHECKPOINT.format(pages=max(1, wal // db.execute(_PAGE_SIZE).fetchone()[0])))
        return db

    @contextlib.contextmanager
    def _transaction(self) -> Iterator[None]:
        """One write transaction: no other process writes between its statements, and an error undoes them all."""
        self._db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self._db.execute("COMMIT")
        except BaseException:
            if self._db.in_transaction:
                self._db.execute("ROLLBACK")
            raise

    def _touch(self, keys: list[str], now: float) -> None:
        """Mark ``keys`` read now, or leave them as they are when another thread or process is writing: a read
        never waits or fails for it."""
        import sqlite3

        self._reader.execute(_BUSY_TIMEOUT.format(milliseconds=0))
        try:
            for chunk in _chunks(keys):
                self._reader.execute(_TOUCH.format(marks=",".join("?" * len(chunk))), (now, now, *chunk))
        except sqlite3.OperationalError as exc:
            if not _busy(exc):
                logger.warning(MSG_CACHE_UNMARKED, exc.sqlite_errorname)
        finally:
            self._reader.execute(_BUSY_TIMEOUT.format(milliseconds=int(CACHE_SQLITE_BUSY_TIMEOUT_S * 1000)))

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

    def _shrink(self) -> None:
        """Bring a file over the cap, one opened with a smaller cap say, down to the eviction target."""
        if self._used_bytes() <= self.max_bytes:
            return
        target = int(self.max_bytes * CACHE_EVICT_TO)
        more = True
        while more:  # a transaction a batch, so a large file never holds other processes up for long
            with self._transaction():
                used = self._used_bytes()
                more = used > target and self._evict_batch(used - target)
        self._vacuum()

    def _evict_batch(self, excess: int, keep: str | None = None) -> bool:
        """Delete the least recently read entries, never ``keep``, until their sizes reach ``excess`` or a batch is
        full; ``False`` when there are none. A page holds more than entries, so the caller measures again."""
        victims, freed = [], 0
        for key, size in self._db.execute(_OLDEST, (keep, CACHE_SWEEP_BATCH)).fetchall():
            victims.append(key)
            freed += size
            if freed >= excess:
                break
        if victims:
            self._db.execute(_DELETE.format(marks=",".join("?" * len(victims))), victims)
        return bool(victims)


class AsyncSqliteCacheStore:
    """:class:`SqliteCacheStore` for :class:`~web_router.AsyncWebRouter`: each call runs on a worker thread, so a
    write that is cancelled may still finish."""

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
            if not _busy(exc) or time.monotonic() >= deadline:
                db.close()
                raise
            time.sleep(CACHE_SQLITE_OPEN_RETRY_S)


def _busy(exc: sqlite3.OperationalError) -> bool:
    import sqlite3

    # The low byte: the code also says why, as SQLITE_BUSY_RECOVERY does while another process recovers the log.
    return exc.sqlite_errorcode & 0xFF in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)


def _chunks(keys: list[str]) -> Iterator[list[str]]:
    for start in range(0, len(keys), CACHE_SWEEP_BATCH):
        yield keys[start : start + CACHE_SWEEP_BATCH]
