"""Time the ledger's SQL from outside it: each transaction, and the part spent waiting for the budget lock.

The lock wait is the statement that takes the lock: ``BEGIN IMMEDIATE`` on
SQLite, which waits for the database write lock, and ``SELECT ... FOR UPDATE``
on PostgreSQL, which waits for the window rows. A transaction's time runs from
its start to its commit, so it includes the wait. Both are read from SQLAlchemy's
events on each worker's connection, since the Gateway's ledger runs its own SQL.
"""

from __future__ import annotations

import math
import statistics
import threading
import time
from bisect import bisect_left
from collections import Counter
from collections.abc import Callable, Mapping
from itertools import accumulate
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


class Histogram:
    """Timings in buckets 1% wide, from any number of threads: an hour of calls takes the memory of a minute."""

    def __init__(self) -> None:
        self._buckets: Counter[int] = Counter()
        self._guard = threading.Lock()

    def add(self, ms: float) -> None:
        bucket = round(math.log(max(ms, 0.001), 1.01))
        with self._guard:
            self._buckets[bucket] += 1

    def merge(self, buckets: Mapping[str, int]) -> None:
        """Add the :meth:`buckets` another process wrote."""
        with self._guard:
            self._buckets.update({int(bucket): n for bucket, n in buckets.items()})

    def buckets(self) -> dict[str, int]:
        """The timings so far, in a form JSON keeps."""
        with self._guard:
            return {str(bucket): n for bucket, n in self._buckets.items()}

    def summary(self) -> dict[str, float | None]:
        """How many timings, and their p50, p95, p99 and largest in milliseconds, each within 1%."""
        with self._guard:
            buckets = sorted(self._buckets.items())
        seen = list(accumulate(n for _, n in buckets))
        if not seen:
            return {"count": 0} | dict.fromkeys(RANKS)
        ranks = {name: buckets[bisect_left(seen, share * seen[-1])][0] for name, share in RANKS.items()}
        return {"count": seen[-1]} | {name: round(1.01**bucket, 3) for name, bucket in ranks.items()}


RANKS = {"p50": 0.50, "p95": 0.95, "p99": 0.99, "max": 1.0}
