"""Time the ledger's SQL from outside it: each transaction, and the part spent waiting for the budget lock.

The lock wait is the statement that takes the lock: ``BEGIN IMMEDIATE`` on
SQLite, which waits for the database write lock, and ``SELECT ... FOR UPDATE``
on PostgreSQL, which waits for the window rows. A transaction's time runs from
its start to its commit, so it includes the wait. Both are read from SQLAlchemy's
events on each worker's connection, since the Gateway's ledger runs its own SQL.
"""

from __future__ import annotations

import statistics
import threading
import time
from collections.abc import Callable
from typing import Any

from sqlalchemy import event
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


def timed(db: Db, clock: Clock) -> Db:
    """Report ``db``'s lock waits and committed transaction times to ``clock``; returns ``db``."""
    started: dict[str, float] = {}

    def before(conn: Any, cursor: Any, statement: str, *_: Any) -> None:
        if _takes_lock(statement):
            started["lock"] = time.perf_counter()
            started.setdefault("tx", started["lock"])  # SQLite's BEGIN IMMEDIATE may run before our begin

    def after(conn: Any, cursor: Any, statement: str, *_: Any) -> None:
        if _takes_lock(statement):
            clock.add(clock.lock_waits, started.pop("lock"))

    listeners: dict[str, Callable[..., Any]] = {
        "before_cursor_execute": before,
        "after_cursor_execute": after,
        "begin": lambda conn: started.setdefault("tx", time.perf_counter()),
        "commit": lambda conn: clock.add(clock.transactions, started.pop("tx")),
        "rollback": lambda conn: started.pop("tx", None),
    }
    for name, listener in listeners.items():
        event.listen(db.connection, name, listener)
    return db


def percentiles(samples: list[float]) -> dict[str, float | None]:
    """p50 and p99 in milliseconds, rounded; ``None`` with fewer than two samples."""
    if len(samples) < 2:
        return {"p50": None, "p99": None}
    cuts = statistics.quantiles(samples, n=100, method="inclusive")
    return {"p50": round(cuts[49], 3), "p99": round(cuts[98], 3)}
