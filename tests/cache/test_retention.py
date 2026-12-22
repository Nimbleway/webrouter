"""The memory and SQLite stores bound themselves: a size cap with least-recently-read eviction, and expiry sweeps."""

from __future__ import annotations

import os
import stat
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path

import pytest

from tests.cache._stores import Clock, page_entry, search_entry
from web_router import ConfigurationError
from web_router.cache import CacheEntryTooLargeError, MemoryCacheStore, SqliteCacheStore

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


@pytest.mark.parametrize("kind", ["memory", "sqlite"])
def test_an_eviction_brings_the_store_down_to_ninety_percent_of_its_cap(tmp_path: Path, kind: str) -> None:
    store: MemoryCacheStore | SqliteCacheStore
    store = MemoryCacheStore(max_bytes=CAP) if kind == "memory" else SqliteCacheStore(tmp_path / "c.db", max_bytes=CAP)
    sizes = []
    for n in range(150):
        store.set(f"k{n}", page_entry(4_000, url=f"https://example.com/{n}"), 3_600)
        sizes.append(store.size_bytes)

    evicted_at = next(n for n in range(1, len(sizes)) if sizes[n] < sizes[n - 1])
    assert sizes[evicted_at] <= CAP * 0.9


def test_memory_sweeps_expired_entries_every_hundred_writes() -> None:
    clock = Clock()
    store = MemoryCacheStore(clock=clock)
    store.set("short", page_entry(2_000), 10)
    clock.now += 11
    for n in range(98):
        store.set(f"k{n}", search_entry(), 3_600)
    before = store.size_bytes

    store.set("k98", search_entry(), 3_600)  # the hundredth write

    assert store.size_bytes < before


def test_sqlite_runs_in_write_ahead_logging(tmp_path: Path) -> None:
    store = SqliteCacheStore(tmp_path / "c.db")

    assert store._db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert store._db.execute("PRAGMA auto_vacuum").fetchone()[0] == 2  # incremental
    assert store._db.execute("PRAGMA synchronous").fetchone()[0] == 1  # normal: no fsync on every read and write


def test_a_file_created_empty_beforehand_still_vacuums(tmp_path: Path) -> None:
    path = tmp_path / "c.db"
    path.touch()

    assert SqliteCacheStore(path)._db.execute("PRAGMA auto_vacuum").fetchone()[0] == 2


@pytest.mark.skipif(os.name != "posix", reason="file modes are POSIX")
def test_a_new_cache_file_and_its_folder_are_the_owners_alone(tmp_path: Path) -> None:
    store = SqliteCacheStore(tmp_path / "made" / "c.db")
    store.set("k", search_entry(), 60)

    assert stat.S_IMODE(os.stat(tmp_path / "made").st_mode) == 0o700
    for name in ("c.db", "c.db-wal"):
        assert stat.S_IMODE(os.stat(tmp_path / "made" / name).st_mode) == 0o600


def test_connections_opening_a_new_file_together_all_succeed(tmp_path: Path) -> None:
    for trial in range(10):
        path = tmp_path / f"c{trial}.db"
        with ThreadPoolExecutor(8) as pool:
            barrier = threading.Barrier(8)

            def open_it(path: Path = path, barrier: threading.Barrier = barrier) -> None:
                barrier.wait()
                SqliteCacheStore(path).close()

            for future in [pool.submit(open_it) for _ in range(8)]:
                future.result()


def test_a_sqlite_cap_too_small_for_the_schema_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="at least"):
        SqliteCacheStore(tmp_path / "c.db", max_bytes=10_000)


def test_the_package_imports_without_sqlite(tmp_path: Path) -> None:
    code = (
        "import sys; sys.modules['sqlite3'] = None\n"
        "import web_router.cache as cache\n"
        "try:\n    cache.SqliteCacheStore(sys.argv[1])\nexcept ImportError:\n    print('refused')\n"
    )
    result = subprocess.run([sys.executable, "-c", code, str(tmp_path / "c.db")], capture_output=True, text=True)

    assert result.stdout.strip() == "refused", result.stderr


# SQLite's 310,000 is under the eviction target on its own, and over it with the pages the schema takes.
@pytest.mark.parametrize(("kind", "size"), [("memory", 390_000), ("sqlite", 390_000), ("sqlite", 310_000)])
def test_an_entry_the_cap_cannot_hold_is_refused_and_evicts_nothing(tmp_path: Path, kind: str, size: int) -> None:
    store: MemoryCacheStore | SqliteCacheStore
    store = MemoryCacheStore(max_bytes=CAP) if kind == "memory" else SqliteCacheStore(tmp_path / "c.db", max_bytes=CAP)
    kept = [f"k{n}" for n in range(5)]
    for key in kept:
        store.set(key, page_entry(4_000), 3_600)

    with pytest.raises(CacheEntryTooLargeError) as caught:
        store.set("k0", page_entry(size), 3_600)

    assert caught.value.size > caught.value.limit
    assert None not in store.get_many(kept)


def test_a_file_reopened_with_a_smaller_cap_is_brought_under_it(tmp_path: Path) -> None:
    clock = Clock()
    path = tmp_path / "c.db"
    store = SqliteCacheStore(path, clock=clock)
    for n in range(700):  # more than one batch of evictions
        clock.now += 1
        store.set(f"k{n}", page_entry(2_000), 3_600)
    store.close()

    reopened = SqliteCacheStore(path, max_bytes=CAP, clock=clock)

    assert 0 < reopened.size_bytes <= CAP * 0.9
    first, newest = reopened.get_many(["k0", "k699"])
    assert first is None
    assert newest is not None
    reopened.close()
    assert os.path.getsize(path) <= CAP


def test_a_sweep_deletes_more_than_one_batch(tmp_path: Path) -> None:
    clock = Clock()
    store = SqliteCacheStore(tmp_path / "c.db", clock=clock)
    for n in range(1_100):
        store.set(f"k{n}", search_entry(results=1), 10_000)
    clock.now += 10_001
    store._sweep(clock())

    assert store._db.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 0


def test_the_write_ahead_log_is_trimmed_after_a_burst(tmp_path: Path) -> None:
    store = SqliteCacheStore(tmp_path / "c.db", max_bytes=CAP)
    for n in range(300):
        store.set(f"k{n}", page_entry(4_000), 3_600)
    store.set("small", search_entry(), 3_600)

    assert os.path.getsize(tmp_path / "c.db-wal") <= CAP * 0.2


def test_a_rewrite_makes_an_entry_the_most_recent_in_memory() -> None:
    store = MemoryCacheStore()
    for key in ("first", "second", "first"):
        store.set(key, search_entry(), 60)

    assert list(store._slots) == ["second", "first"]  # evicted from the front


def test_a_closed_memory_store_counts_from_zero() -> None:
    store = MemoryCacheStore()
    store.set("k", page_entry(2_000), 60)
    store.close()

    assert store.size_bytes == 0


@pytest.mark.parametrize("kind", ["memory", "sqlite"])
def test_threads_sharing_a_store_keep_its_count_and_its_cap(
    tmp_path: Path, kind: str, request: pytest.FixtureRequest
) -> None:
    request.addfinalizer(partial(sys.setswitchinterval, sys.getswitchinterval()))
    sys.setswitchinterval(1e-6)  # threads take turns often enough to meet inside a write
    store: MemoryCacheStore | SqliteCacheStore
    store = MemoryCacheStore(max_bytes=CAP) if kind == "memory" else SqliteCacheStore(tmp_path / "c.db", max_bytes=CAP)

    def work(worker: int) -> None:
        for n in range(40):
            store.set(f"k{worker}-{n}", page_entry(4_000), 3_600)
            store.get_many([f"k{worker}-{n}", "missing"])

    with ThreadPoolExecutor(4) as pool:
        for future in [pool.submit(work, worker) for worker in range(4)]:
            future.result()

    assert 0 < store.size_bytes <= CAP
    if isinstance(store, MemoryCacheStore):
        assert store.size_bytes == sum(len(slot.blob) for slot in store._slots.values())
