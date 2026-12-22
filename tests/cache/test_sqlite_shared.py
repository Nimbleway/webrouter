"""Several connections or threads on one SQLite file: none loses, ages or waits on what another is doing."""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from tests.cache._stores import Clock, page_entry, search_entry
from web_router.cache import SqliteCacheStore
from web_router.cache.sqlite import _busy

CAP = 400_000


class _Interrupted:
    """A connection that lets another one act just before each statement containing ``marker``."""

    def __init__(self, db: sqlite3.Connection, marker: str, act: Callable[[], None]) -> None:
        self._db, self._marker, self._act = db, marker, act

    def execute(self, sql: str, *args: Any) -> sqlite3.Cursor:
        if self._marker in sql:
            self._act()
        return self._db.execute(sql, *args)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._db, name)


def test_an_eviction_never_deletes_what_another_connection_just_wrote(tmp_path: Path) -> None:
    clock = Clock()
    store = SqliteCacheStore(tmp_path / "c.db", max_bytes=CAP, clock=clock)
    other = sqlite3.connect(tmp_path / "c.db", timeout=0, isolation_level=None)
    rewritten: list[str] = []

    def rewrite_the_oldest() -> None:
        [(key,)] = other.execute("SELECT key FROM entries ORDER BY last_read_at LIMIT 1").fetchall()
        try:
            other.execute("UPDATE entries SET last_read_at = 9e9 WHERE key = ?", (key,))
        except sqlite3.OperationalError:
            return  # the eviction holds the file: the other writer waits its turn
        rewritten.append(key)

    evictions: list[int] = []

    def before_delete() -> None:
        evictions.append(1)
        rewrite_the_oldest()

    store._db = _Interrupted(store._db, "DELETE FROM entries WHERE key IN (?", before_delete)  # type: ignore[assignment]
    for n in range(150):
        clock.now += 1
        store.set(f"k{n}", page_entry(4_000), 3_600)

    assert evictions
    assert None not in store.get_many(rewritten)


def test_a_read_never_makes_an_entry_older_than_a_later_write(tmp_path: Path) -> None:
    clock, later = Clock(), Clock()
    later.now += 100
    store = SqliteCacheStore(tmp_path / "c.db", clock=clock)
    other = SqliteCacheStore(tmp_path / "c.db", clock=later)
    store.set("k", search_entry("old"), 3_600)
    store._reader = _Interrupted(  # type: ignore[assignment]
        store._reader, "UPDATE entries SET last_read_at", lambda: other.set("k", search_entry("new"), 3_600)
    )

    store.get_many(["k"])

    assert other._db.execute("SELECT last_read_at FROM entries").fetchone()[0] == later.now


def test_a_read_does_not_wait_for_another_connections_write(tmp_path: Path) -> None:
    store = SqliteCacheStore(tmp_path / "c.db")
    store.set("k", search_entry(), 3_600)
    other = sqlite3.connect(tmp_path / "c.db", isolation_level=None)
    other.execute("BEGIN IMMEDIATE")

    started = time.monotonic()
    [got] = store.get_many(["k"])

    assert got is not None
    assert time.monotonic() - started < 2  # a write waits five seconds before it gives up
    other.execute("ROLLBACK")
    assert store._reader.execute("PRAGMA busy_timeout").fetchone()[0] == 5_000


def test_a_read_does_not_wait_for_a_write_stuck_on_another_thread(tmp_path: Path) -> None:
    store = SqliteCacheStore(tmp_path / "c.db")
    store.set("k", search_entry(), 3_600)
    other = sqlite3.connect(tmp_path / "c.db", isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    with ThreadPoolExecutor(1) as pool:
        stuck = pool.submit(store.set, "j", search_entry(), 3_600)
        while not store._lock.locked():
            time.sleep(0.01)

        started = time.monotonic()
        [got] = store.get_many(["k"])
        waited = time.monotonic() - started
        other.execute("ROLLBACK")
        stuck.result()

    assert got is not None
    assert waited < 2  # the stuck write waits up to five seconds
    assert store.get_many(["j"]) != [None]


def test_a_read_that_cannot_be_recorded_is_served_and_logged_without_content(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    clock = Clock()
    store = SqliteCacheStore(tmp_path / "c.db", clock=clock)
    store.set("k", search_entry("secret query"), 3_600)
    clock.now += 1
    store._reader.execute("PRAGMA query_only = ON")

    assert store.get_many(["k"])[0] is not None

    assert "SQLITE_READONLY" in caplog.text
    assert "secret query" not in caplog.text


def test_a_store_in_memory_reads_what_it_wrote() -> None:
    store = SqliteCacheStore(":memory:")
    store.set("k", search_entry(), 3_600)

    assert store.get_many(["k"]) == [search_entry()]
    store.close()


def test_every_kind_of_lock_conflict_counts_as_busy(tmp_path: Path) -> None:
    SqliteCacheStore(tmp_path / "c.db").close()
    reader = sqlite3.connect(tmp_path / "c.db", timeout=0, isolation_level=None)
    writer = sqlite3.connect(tmp_path / "c.db", timeout=0, isolation_level=None)
    reader.execute("BEGIN")
    reader.execute("SELECT * FROM entries").fetchall()
    writer.execute("INSERT INTO entries VALUES ('k', x'00', 1, 1, 1)")

    with pytest.raises(sqlite3.OperationalError) as raised:
        reader.execute("DELETE FROM entries")

    assert raised.value.sqlite_errorcode == sqlite3.SQLITE_BUSY_SNAPSHOT  # not SQLITE_BUSY itself
    assert _busy(raised.value)


class _Locked(sqlite3.Connection):
    """A connection to a file another process is setting up: its first ``refusals`` pragmas find it locked."""

    refusals = 0
    closed = False

    def execute(self, sql: str, *args: Any) -> sqlite3.Cursor:
        if sql.startswith("PRAGMA journal_mode") and type(self).refusals:
            type(self).refusals -= 1
            error = sqlite3.OperationalError("database is locked")
            error.sqlite_errorcode = sqlite3.SQLITE_BUSY
            raise error
        return super().execute(sql, *args)

    def close(self) -> None:
        type(self).closed = True
        super().close()


@pytest.mark.parametrize(("refusals", "waits_s", "opens"), [(1, 5, True), (1_000, 0.05, False)])
def test_opening_a_locked_new_file_retries_then_gives_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, refusals: int, waits_s: float, opens: bool
) -> None:
    connect = sqlite3.connect
    monkeypatch.setattr(_Locked, "refusals", refusals)
    monkeypatch.setattr(_Locked, "closed", False)
    monkeypatch.setattr(sqlite3, "connect", lambda *args, **kwargs: connect(*args, factory=_Locked, **kwargs))
    monkeypatch.setattr("web_router.cache._sqlite_db.CACHE_SQLITE_BUSY_TIMEOUT_S", waits_s)
    monkeypatch.setattr("web_router.cache._sqlite_db.CACHE_SQLITE_OPEN_RETRY_S", 0.001)

    if opens:
        SqliteCacheStore(tmp_path / "c.db").set("k", search_entry(), 60)
    else:
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            SqliteCacheStore(tmp_path / "c.db")

    assert _Locked.closed is not opens
