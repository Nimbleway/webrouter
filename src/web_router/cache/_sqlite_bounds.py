"""What keeps a SQLite cache bounded: sweeping expired rows, evicting the least recently read, freeing the pages.

Each takes the open connection; the store holds its lock around them.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from functools import partial
from typing import TYPE_CHECKING

from web_router.cache._sqlite_db import DELETE, OLDEST, PAGE_SIZE, SWEEP, USED_PAGES, VACUUM, transaction
from web_router.constants_cache import CACHE_EVICT_TO, CACHE_SWEEP_BATCH

if TYPE_CHECKING:
    import sqlite3


def used_bytes(db: sqlite3.Connection) -> int:
    """The bytes the pages in use take: what the file holds, less the pages it has freed."""
    pages: int = db.execute(USED_PAGES).fetchone()[0]
    size: int = db.execute(PAGE_SIZE).fetchone()[0]
    return pages * size


def vacuum(db: sqlite3.Connection) -> None:
    """Hand the freed pages back to the file system."""
    # The pragma frees one page per step. Python 3.11's cursor steps a pragma once when its rows have no
    # columns, whatever is read from it; executescript runs a statement to the end on every version.
    db.executescript(VACUUM)


def sweep(db: sqlite3.Connection, now: float) -> None:
    """Delete expired rows a batch at a time, then hand the freed pages back."""
    deleted = 0
    while (count := db.execute(SWEEP, (now, CACHE_SWEEP_BATCH)).rowcount) > 0:
        deleted += count
        if count < CACHE_SWEEP_BATCH:
            break
    if deleted:
        vacuum(db)


def shrink(db: sqlite3.Connection, max_bytes: int) -> None:
    """Bring a file over the cap, one opened with a smaller cap say, down to the eviction target."""
    if used_bytes(db) <= max_bytes:
        return
    # A transaction a batch, so a large file never holds other processes up for long.
    evict(db, int(max_bytes * CACHE_EVICT_TO), batch=partial(transaction, db))
    vacuum(db)


def evict(
    db: sqlite3.Connection,
    target: int,
    *,
    keep: str | None = None,
    batch: Callable[[], AbstractContextManager[None]] = nullcontext,
) -> int:
    """Delete the least recently read entries, never ``keep``, until the file uses ``target`` bytes, each batch inside
    ``batch()``; the bytes still over it when there is nothing left to delete."""
    while True:
        with batch():
            over = used_bytes(db) - target
            if over <= 0 or not _evict_batch(db, over, keep):
                return max(0, over)


def _evict_batch(db: sqlite3.Connection, excess: int, keep: str | None) -> bool:
    """Delete entries until their sizes reach ``excess`` or a batch is full; ``False`` when there are none. A page
    holds more than entries, so the caller measures again."""
    victims, freed = [], 0
    for key, size in db.execute(OLDEST, (keep, CACHE_SWEEP_BATCH)).fetchall():
        victims.append(key)
        freed += size
        if freed >= excess:
            break
    if victims:
        db.execute(DELETE.format(marks=",".join("?" * len(victims))), victims)
    return bool(victims)
