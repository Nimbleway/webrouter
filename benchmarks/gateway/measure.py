"""Replay one trace with one strategy on one fresh ledger, and report what it did.

Workers start together, each on its own connection and router, and take every
``workers``-th call of the trace. The result is one flat row: what became of the
calls, the holds refused and how many of those were false, the window's use, the
throughput, and the lock waits and transaction times the ledger saw.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from typing import Any

from benchmarks.gateway.holds import STRATEGIES, Agent, Tally
from benchmarks.gateway.stores import Ledger
from benchmarks.gateway.timing import Clock, TimedDb, percentiles
from benchmarks.gateway.trace import Trace
from benchmarks.gateway.vendor import TraceVendor
from tests.gateway.accounting.audit import audit, window
from tests.gateway.accounting.concurrency import contend
from tests.gateway.accounting.db import Db
from tests.gateway.accounting.schema import ensure_window

from web_router import WebRouter

MICROS = 1_000_000


@dataclass(frozen=True)
class Cell:
    store: str
    strategy: str
    workers: int
    trace: Trace
    limit_micros: int


@dataclass
class _Run:
    tally: Tally
    clock: Clock
    vendor: TraceVendor
    seconds: float
    window: dict[str, int]
    problems: list[str]
    released: int


def _replay(ledger: Ledger, cell: Cell) -> _Run:
    tally, clock, vendor = Tally(), Clock(), TraceVendor(cell.trace)
    strategy, calls = STRATEGIES[cell.strategy], cell.trace.calls
    with ledger() as store, vendor.installed(*cell.trace.chain, methods=["search"]):
        window_id = ensure_window(store.db, f"run-{uuid.uuid4().hex[:8]}", "run", cell.limit_micros)

        def work(db: Db, index: int) -> None:
            timed = TimedDb(db, clock)
            with router(cell.trace) as web:
                agent = Agent(timed, web, vendor, cell.trace, window_id, tally)
                for call in calls[index :: cell.workers]:
                    tally.count(strategy(agent, call))

        started = time.perf_counter()
        contend(store.connect, cell.workers, work)
        seconds = time.perf_counter() - started
        released = store.db.rows("SELECT COUNT(*) FROM reservations WHERE state = 'released'")[0][0]
        return _Run(tally, clock, vendor, seconds, window(store.db, window_id), audit(store.db), released)


def false_refusals(refused: list[tuple[int, int]], spent: int, limit: int) -> int:
    """Refusals of calls whose unrun attempts the window still had room for once the run had settled.

    Judged by what the call would have cost, not by its hold, so a ``402`` can be false too: a hold
    sized for a whole chain can outgrow the room a call that bills a cent would fit in.
    """
    return sum(1 for _, unrun in refused if spent + unrun <= limit)


def router(trace: Trace) -> WebRouter:
    """A worker's router: ``auto`` down the trace's chain, with no keys from the environment."""
    return WebRouter(provider_config={"auto": {"chain": list(trace.chain)}}, use_environment=False)


def refusals(tally: Tally, spent: int, limit: int) -> dict[str, int]:
    statuses = [status for status, _ in tally.refused]
    return {
        "refused_429": statuses.count(429),
        "refused_402": statuses.count(402),
        "false_refusals": false_refusals(tally.refused, spent, limit),
    }


def _usd(micros: int) -> float:
    return round(micros / MICROS, 6)


def measure(ledger: Ledger, cell: Cell) -> dict[str, Any]:
    run = _replay(ledger, cell)
    spent, outcomes = run.window["spent"], run.tally.outcomes
    return {
        "store": cell.store,
        "strategy": cell.strategy,
        "trace": cell.trace.name,
        "workers": cell.workers,
        "calls": len(cell.trace.calls),
        "answered": outcomes.get("answered", 0),
        "failed": outcomes.get("failed", 0),
        **refusals(run.tally, spent, cell.limit_micros),
        "holds": run.tally.holds,
        "holds_released": run.released,
        "attempts": len(run.vendor.ledger.calls),
        "limit_usd": _usd(cell.limit_micros),
        "spent_usd": _usd(spent),
        "vendor_billed_usd": round(run.vendor.ledger.charged(), 6),
        "utilization": round(spent / cell.limit_micros, 4) if cell.limit_micros else 0.0,
        "calls_per_s": round(len(cell.trace.calls) / run.seconds, 1),
        "lock_wait_ms": percentiles(run.clock.lock_waits),
        "lock_wait_total_ms": round(sum(run.clock.lock_waits), 1),
        "sql_ms": percentiles(run.clock.transactions),
        "left_reserved": run.window["reserved"],
        "audit_problems": run.problems,
    }
