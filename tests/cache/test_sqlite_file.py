"""The SQLite store's file: how it is created and opened, swept, shrunk and handed back to the file system."""

from __future__ import annotations

import os
import sqlite3
import stat
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from tests.cache._stores import Clock, page_entry, search_entry
from web_router import ConfigurationError
from web_router.cache import SqliteCacheStore
from web_router.cache._sqlite_bounds import sweep

CAP = 400_000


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


def test_a_sweep_deletes_more_than_one_batch(tmp_path: Path) -> None:
    clock = Clock()
    store = SqliteCacheStore(tmp_path / "c.db", clock=clock)
    for n in range(1_100):
        store.set(f"k{n}", search_entry(results=1), 10_000)
    clock.now += 10_001
    sweep(store._db, clock())

    assert store._db.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 0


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


def test_the_write_ahead_log_is_trimmed_after_a_burst(tmp_path: Path) -> None:
    store = SqliteCacheStore(tmp_path / "c.db", max_bytes=CAP)
    for n in range(300):
        store.set(f"k{n}", page_entry(4_000), 3_600)
    store.set("small", search_entry(), 3_600)

    assert os.path.getsize(tmp_path / "c.db-wal") <= CAP * 0.2


def test_sqlite_creates_the_folder_and_expands_the_home_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))

    store = SqliteCacheStore("~/.webrouter/cache.db")

    assert Path(store.path) == tmp_path / ".webrouter" / "cache.db"
    assert Path(store.path).exists()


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


@pytest.mark.parametrize(
    ("failing", "nth", "connections"),
    [
        ("CREATE TABLE", 1, 1),
        ("PRAGMA wal_autocheckpoint", 1, 1),
        ("PRAGMA wal_autocheckpoint", 2, 2),
        ("DELETE FROM entries", 1, 2),
    ],
    ids=["schema", "writer's log", "reader's log", "sweep"],
)
def test_an_open_that_fails_closes_every_connection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failing: str, nth: int, connections: int
) -> None:
    opened: list[sqlite3.Connection] = []
    closed: list[sqlite3.Connection] = []
    sent: list[str] = []

    class Failing(sqlite3.Connection):
        def execute(self, sql: str, *args: Any) -> sqlite3.Cursor:
            sent.append(sql)
            if sql.startswith(failing) and sum(s.startswith(failing) for s in sent) == nth:
                raise OSError("disk gone")
            return super().execute(sql, *args)

        def close(self) -> None:
            closed.append(self)
            super().close()

    connect = sqlite3.connect

    def recorded(*args: Any, **kwargs: Any) -> sqlite3.Connection:
        opened.append(connect(*args, factory=Failing, **kwargs))
        return opened[-1]

    monkeypatch.setattr(sqlite3, "connect", recorded)

    with pytest.raises(OSError, match="disk gone"):
        SqliteCacheStore(tmp_path / "c.db")

    assert len(opened) == connections
    assert all(db in closed for db in opened)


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
