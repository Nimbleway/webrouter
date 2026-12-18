"""Time the ledger's SQL from outside it: each transaction, and the part spent waiting for the budget lock.

The lock wait is the statement that takes the lock: ``BEGIN IMMEDIATE`` on
SQLite, which waits for the database write lock, and ``SELECT ... FOR UPDATE``
on PostgreSQL, which waits for the window rows. A transaction's time runs from
its start to its commit, so it includes the wait.
"""

from __future__ import annotations

import statistics
import threading
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any

from tests.gateway.accounting.db import Db


class Clock:
    """Every timing of one run, in milliseconds, from any number of threads."""

    def __init__(self) -> None:
        self.lock_waits: list[float] = []
        self.transactions: list[float] = []
        self._guard = threading.Lock()

    def add(self, series: list[float], started: float) -> None:
        elapsed = (time.perf_counter() - started) * 1000
        with self._guard:
            series.append(elapsed)


def _takes_lock(sql: str) -> bool:
    return sql.startswith("BEGIN IMMEDIATE") or sql.rstrip().endswith("FOR UPDATE")


class TimedDb(Db):
    """A ledger connection that reports its lock waits and transaction times to a :class:`Clock`."""

    def __init__(self, db: Db, clock: Clock) -> None:
        super().__init__(db.conn, db.dialect)
        self.clock = clock

    def execute(self, sql: str, params: Sequence[Any] = ()) -> Any:
        if not _takes_lock(sql):
            return super().execute(sql, params)
        started = time.perf_counter()
        try:
            return super().execute(sql, params)
        finally:
            self.clock.add(self.clock.lock_waits, started)

    @contextmanager
    def transaction(self) -> Iterator[Db]:
        started = time.perf_counter()
        with super().transaction() as db:
            yield db
        self.clock.add(self.clock.transactions, started)


def percentiles(samples: list[float]) -> dict[str, float | None]:
    """p50 and p99 in milliseconds, rounded; ``None`` with fewer than two samples."""
    if len(samples) < 2:
        return {"p50": None, "p99": None}
    cuts = statistics.quantiles(samples, n=100, method="inclusive")
    return {"p50": round(cuts[49], 3), "p99": round(cuts[98], 3)}
