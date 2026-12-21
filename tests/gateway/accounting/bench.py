"""Measure reserve-and-settle pairs on one shared window: throughput and SQL latency.

    uv run python -m tests.gateway.accounting.bench

Runs SQLite (WAL, threads in one process), then PostgreSQL when
``WEBROUTER_TEST_POSTGRES_URL`` or ``WEBROUTER_TEST_POSTGRES=docker`` provides
one, at 1, 4 and 16 concurrent connections. Each pair is one reserve and one
settle, including the event and outbox writes, with no provider time between.
A measurement, not a test: nothing here asserts a number.
"""

from __future__ import annotations

import statistics
import tempfile
import time
import uuid
from collections.abc import Callable
from pathlib import Path

from tests.gateway import postgres as server
from tests.gateway.accounting import postgres
from tests.gateway.accounting.admission import Outcome, reserve
from tests.gateway.accounting.concurrency import contend
from tests.gateway.accounting.db import Db, Store, connect_postgres, connect_sqlite
from tests.gateway.accounting.schema import create_schema, ensure_window
from tests.gateway.accounting.settlement import settle

PAIRS_PER_WORKER = 300


def _create(db: Db) -> None:
    try:
        create_schema(db)
    finally:
        db.close()


def _run(dialect: str, connect: Callable[[], Db], workers: int) -> str:
    store = Store(dialect, connect)
    try:
        return _measure(store.connect, workers)
    finally:
        store.close()


def _measure(connect: Callable[[], Db], workers: int) -> str:
    window = ensure_window(connect(), f"shared-{uuid.uuid4().hex[:8]}", "day", 10**15)

    def worker(db: Db, index: int) -> list[float]:
        timings = []
        for pair in range(PAIRS_PER_WORKER):
            started = time.perf_counter()
            assert reserve(db, f"{window}-{index}-{pair}", [window], 100, lease_until=10**12) is Outcome.ADMITTED
            settle(db, f"{window}-{index}-{pair}", 90)
            timings.append((time.perf_counter() - started) * 1000)
        return timings

    started = time.perf_counter()
    per_worker = contend(connect, workers, worker)
    elapsed = time.perf_counter() - started
    timings = sorted(t for worker_timings in per_worker for t in worker_timings)
    cuts = statistics.quantiles(timings, n=100)
    rate = len(timings) / elapsed
    spread = f"p50 {cuts[49]:6.2f} ms  p95 {cuts[94]:6.2f} ms  p99 {cuts[98]:6.2f} ms"
    return f"{workers:>3} conn  {rate:8.0f} pairs/s  {spread}"


def _sqlite() -> None:
    with tempfile.TemporaryDirectory() as folder:
        path = str(Path(folder) / "bench.sqlite3")
        _create(connect_sqlite(path))
        for workers in (1, 4, 16):
            print("sqlite    ", _run("sqlite", lambda: connect_sqlite(path), workers))


def _postgres(url: str) -> None:
    with postgres.scratch_schema(url, "bench") as schema:
        _create(connect_postgres(url, schema))
        for workers in (1, 4, 16):
            print("postgres  ", _run("postgres", lambda: connect_postgres(url, schema), workers))


def main() -> None:
    _sqlite()
    try:
        with server.server() as url:
            _postgres(url)
    except server.Unavailable as reason:
        print(f"postgres   skipped: {reason}")
    except server.Required as reason:
        raise SystemExit(f"postgres   cannot run: {reason}") from None


if __name__ == "__main__":
    main()
