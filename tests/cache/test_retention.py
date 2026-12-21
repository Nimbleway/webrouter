"""The memory and SQLite stores bound themselves: a size cap with least-recently-read eviction, and expiry sweeps."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.cache._stores import Clock, page_entry, search_entry
from web_router import ConfigurationError
from web_router.cache import MemoryCacheStore, SqliteCacheStore

CAP = 400_000


def test_the_sqlite_file_stays_under_its_cap_after_twice_the_cap_is_written(tmp_path: Path) -> None:
    path = tmp_path / "cache.db"
    store = SqliteCacheStore(path, max_bytes=CAP)
    written = 0
    for n in range(250):
        entry = page_entry(4_000, url=f"https://example.com/{n}")
        store.set(f"k{n}", entry, 3_600)
        written += len(entry.payload.content) // 2
        assert store.size_bytes <= CAP
    store.close()

    assert written > 2 * CAP
    assert os.path.getsize(path) <= CAP


def test_memory_holds_no_more_than_its_cap(tmp_path: Path) -> None:
    store = MemoryCacheStore(max_bytes=CAP)
    for n in range(200):
        store.set(f"k{n}", page_entry(4_000, url=f"https://example.com/{n}"), 3_600)
        assert store.size_bytes <= CAP


@pytest.mark.parametrize("kind", ["memory", "sqlite"])
def test_the_least_recently_read_entry_is_evicted_first(tmp_path: Path, kind: str) -> None:
    clock = Clock()
    if kind == "memory":
        store: MemoryCacheStore | SqliteCacheStore = MemoryCacheStore(max_bytes=CAP, clock=clock)
    else:
        store = SqliteCacheStore(tmp_path / "cache.db", max_bytes=CAP, clock=clock)
    store.set("first", page_entry(4_000, url="https://example.com/first"), 3_600)
    clock.now += 1
    store.set("second", page_entry(4_000, url="https://example.com/second"), 3_600)
    # Enough pages to pass the cap, with "first" read after each, so "second" is always the least recently read.
    for n in range(CAP // 4_000 + 10):
        clock.now += 1
        store.set(f"fill{n}", page_entry(4_000, url=f"https://example.com/{n}"), 3_600)
        store.get_many(["first"])

    first, second, newest = store.get_many(["first", "second", f"fill{n}"])
    assert first is not None
    assert second is None
    assert newest is not None


def test_sqlite_sweeps_expired_rows_when_it_opens_and_every_hundred_writes(tmp_path: Path) -> None:
    clock = Clock()
    path = tmp_path / "cache.db"
    store = SqliteCacheStore(path, clock=clock)
    store.set("short", search_entry(), 10)
    store.close()
    clock.now += 11

    reopened = SqliteCacheStore(path, clock=clock)
    assert reopened._db.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 0

    reopened.set("short", search_entry(), 10)
    clock.now += 11
    for n in range(99):
        reopened.set(f"k{n}", search_entry(), 3_600)
    assert reopened._db.execute("SELECT COUNT(*) FROM entries WHERE key = 'short'").fetchone()[0] == 0


def test_sqlite_hands_freed_space_back_to_the_file_system(tmp_path: Path) -> None:
    clock = Clock()
    path = tmp_path / "cache.db"
    store = SqliteCacheStore(path, clock=clock)
    for n in range(50):
        store.set(f"k{n}", page_entry(4_000, url=f"https://example.com/{n}"), 10)
    store._db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    full = os.path.getsize(path)
    store.close()
    clock.now += 11

    SqliteCacheStore(path, clock=clock).close()

    assert os.path.getsize(path) < full / 4


def test_sqlite_creates_the_folder_and_expands_the_home_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))

    store = SqliteCacheStore("~/.webrouter/cache.db")

    assert Path(store.path) == tmp_path / ".webrouter" / "cache.db"
    assert Path(store.path).exists()


@pytest.mark.parametrize("value", [0, -5, True, 1.5])
def test_a_size_limit_that_is_not_a_positive_whole_number_is_refused(value: int) -> None:
    with pytest.raises(ConfigurationError, match="max_bytes"):
        MemoryCacheStore(max_bytes=value)
