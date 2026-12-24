"""The SQLite cache's file and statements: opening it, one write transaction, and which errors mean it is busy."""

from __future__ import annotations

import contextlib
import os
import time
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

from web_router.constants_cache import (
    CACHE_SQLITE_BUSY_TIMEOUT_S,
    CACHE_SQLITE_FILE_MODE,
    CACHE_SQLITE_FOLDER_MODE,
    CACHE_SQLITE_MEMORY,
    CACHE_SQLITE_OPEN_RETRY_S,
    CACHE_SQLITE_WAL_BYTES,
    CACHE_SWEEP_BATCH,
)

if TYPE_CHECKING:
    import sqlite3

# auto_vacuum takes effect only before the first table exists, and on a file another process is creating it must
# still come before WAL: so it is always sent first, and is a no-op on a file that already has its tables.
# NORMAL: in WAL mode a power cut may lose the last writes but never damages the file,
# and only a checkpoint waits on the disk.
PRAGMAS = ("PRAGMA auto_vacuum = INCREMENTAL", "PRAGMA journal_mode = WAL", "PRAGMA synchronous = NORMAL")
SCHEMA = (
    "CREATE TABLE IF NOT EXISTS entries ("
    "key TEXT PRIMARY KEY, entry BLOB NOT NULL, size INTEGER NOT NULL, "
    "expires_at REAL NOT NULL, last_read_at REAL NOT NULL)",
    "CREATE INDEX IF NOT EXISTS entries_expires_at ON entries (expires_at)",
    "CREATE INDEX IF NOT EXISTS entries_last_read_at ON entries (last_read_at)",
)
UPSERT = (
    "INSERT INTO entries (key, entry, size, expires_at, last_read_at) VALUES (?, ?, ?, ?, ?) "
    "ON CONFLICT (key) DO UPDATE SET entry = excluded.entry, size = excluded.size, "
    "expires_at = excluded.expires_at, last_read_at = excluded.last_read_at"
)
SELECT = "SELECT key, entry FROM entries WHERE expires_at > ? AND key IN ({marks})"
# Never backwards: another process may have written the entry again since it was read.
TOUCH = "UPDATE entries SET last_read_at = ? WHERE last_read_at < ? AND key IN ({marks})"
DELETE = "DELETE FROM entries WHERE key IN ({marks})"
SWEEP = "DELETE FROM entries WHERE key IN (SELECT key FROM entries WHERE expires_at <= ? LIMIT ?)"
OLDEST = "SELECT key, size FROM entries WHERE key IS NOT ? ORDER BY last_read_at LIMIT ?"
USED_PAGES = (
    "SELECT (SELECT page_count FROM pragma_page_count()) - (SELECT freelist_count FROM pragma_freelist_count())"
)
PAGE_SIZE = "PRAGMA page_size"
VACUUM = "PRAGMA incremental_vacuum"
WAL_LIMIT = "PRAGMA journal_size_limit = {size}"
WAL_CHECKPOINT = "PRAGMA wal_autocheckpoint = {pages}"
BUSY_TIMEOUT = "PRAGMA busy_timeout = {milliseconds}"


def resolved(path: str | os.PathLike[str]) -> str:
    """``path`` with ``~`` expanded, its folder and file created if missing."""
    if os.fspath(path) == CACHE_SQLITE_MEMORY:
        return CACHE_SQLITE_MEMORY
    file = Path(path).expanduser()
    # The file holds every query and page stored: a folder made here, and the file, are the owner's alone.
    # SQLite gives the -wal and -shm files it creates the database file's mode.
    file.parent.mkdir(mode=CACHE_SQLITE_FOLDER_MODE, parents=True, exist_ok=True)
    os.close(os.open(file, os.O_CREAT | os.O_RDWR, CACHE_SQLITE_FILE_MODE))
    return str(file)


def connected(path: str, max_bytes: int) -> sqlite3.Connection:
    """The open file, its write-ahead log held to a share of ``max_bytes``; closed again if setting it up fails."""
    import sqlite3  # here, so a Python built without SQLite can still import the package

    db = sqlite3.connect(path, timeout=CACHE_SQLITE_BUSY_TIMEOUT_S, isolation_level=None, check_same_thread=False)
    try:
        _set_up(db)
        wal = min(CACHE_SQLITE_WAL_BYTES, max_bytes // 10)
        db.execute(WAL_LIMIT.format(size=wal))
        db.execute(WAL_CHECKPOINT.format(pages=max(1, wal // db.execute(PAGE_SIZE).fetchone()[0])))
    except BaseException:
        db.close()
        raise
    return db


@contextlib.contextmanager
def transaction(db: sqlite3.Connection) -> Iterator[None]:
    """One write transaction: no other process writes between its statements, and an error undoes them all."""
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.execute("COMMIT")
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise


def _set_up(db: sqlite3.Connection) -> None:
    """Set the pragmas and schema, waiting out another process setting up the same new file."""
    import sqlite3

    # Switching to WAL does not wait on the busy timeout, so two processes opening a new file together can see
    # "database is locked" at once: retry until the same timeout has passed.
    deadline = time.monotonic() + CACHE_SQLITE_BUSY_TIMEOUT_S
    while True:
        try:
            for statement in (*PRAGMAS, *SCHEMA):
                db.execute(statement)
            return
        except sqlite3.OperationalError as exc:
            if not busy(exc) or time.monotonic() >= deadline:
                raise
            time.sleep(CACHE_SQLITE_OPEN_RETRY_S)


def busy(exc: sqlite3.OperationalError) -> bool:
    """Whether another connection holds the file: worth waiting for, unlike any other failure."""
    import sqlite3

    # The low byte: the code also says why, as SQLITE_BUSY_RECOVERY does while another process recovers the log.
    return exc.sqlite_errorcode & 0xFF in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)


def chunks(keys: list[str]) -> Iterator[list[str]]:
    """``keys`` in lists one statement can take."""
    for start in range(0, len(keys), CACHE_SWEEP_BATCH):
        yield keys[start : start + CACHE_SWEEP_BATCH]
