"""The $10 window: twenty $0.50 holds fill it, though each call bills only $0.01.

Forty agents ask at the same instant, and every call is still running when the
last of them asks. Twenty holds fit and twenty get ``429``: the window is full of
holds while $0.00 has been spent. Once the calls settle, the refused twenty
retry. With $0.01 actuals the window has spent $0.20 and nearly all of them fit,
so the first ``429`` was a false refusal. With $0.50 actuals the window has
spent its $10, and every retry gets ``402``: no amount of waiting frees it.
"""

from __future__ import annotations

import threading
import uuid
from typing import Any

from benchmarks.gateway.holds import Agent, Tally, whole_chain
from benchmarks.gateway.measure import MICROS, false_refusals
from benchmarks.gateway.stores import Ledger
from benchmarks.gateway.trace import Call, Trace, single
from benchmarks.gateway.vendor import TraceVendor
from tests.gateway.accounting.audit import audit, window
from tests.gateway.accounting.concurrency import contend
from tests.gateway.accounting.db import Db, Store
from tests.gateway.accounting.schema import ensure_window

from web_router import WebRouter

LIMIT_MICROS = 10 * MICROS
AGENTS = 40
HOLD_USD = "0.50"


def _wave(store: Store, vendor: TraceVendor, trace: Trace, calls: list[Call], window_id: int) -> Tally:
    """Every call at once, each with its own connection; none is dispatched until every hold is decided."""
    tally, everyone = Tally(), threading.Barrier(len(calls), timeout=60)

    def agent(db: Db, index: int) -> None:
        with WebRouter(provider_config={"auto": {"chain": list(trace.chain)}}, use_environment=False) as router:
            agent = Agent(db, router, vendor, trace, window_id, tally)
            outcome = whole_chain(agent, calls[index], everyone.wait)
        tally.count(outcome)

    contend(store.connect, len(calls), agent)
    return tally


def _summary(tally: Tally, spent: int) -> dict[str, Any]:
    statuses = [status for status, _ in tally.refused]
    return {
        "answered": tally.outcomes.get("answered", 0),
        "refused_429": statuses.count(429),
        "refused_402": statuses.count(402),
        "false_refusals": false_refusals(tally.refused, spent, LIMIT_MICROS),
        "spent_usd": spent / MICROS,
    }


def run(ledger: Ledger, actual_usd: float, store_name: str) -> dict[str, Any]:
    """Both waves on a fresh ledger; each wave's false refusals are judged by what it left spent."""
    first = single("ten", AGENTS, HOLD_USD, actual_usd, 0.0)
    retries = single("ten-retry", AGENTS, HOLD_USD, actual_usd, 0.0)
    trace = Trace("ten-dollar", first.chain, first.prices, first.calls + retries.calls)
    vendor = TraceVendor(trace)
    with ledger() as store, vendor.installed(*trace.chain, methods=["search"]):
        window_id = ensure_window(store.db, f"ten-{uuid.uuid4().hex[:8]}", "run", LIMIT_MICROS)
        wave1 = _wave(store, vendor, trace, list(first.calls), window_id)
        after1 = window(store.db, window_id)["spent"]
        refused = [i for i, call in enumerate(first.calls) if not _dispatched(vendor, call)]
        wave2 = _wave(store, vendor, trace, [retries.calls[i] for i in refused], window_id)
        after2 = window(store.db, window_id)
        problems = audit(store.db)
    return {
        "store": store_name,
        "actual_usd": actual_usd,
        "limit_usd": LIMIT_MICROS / MICROS,
        "hold_usd": float(HOLD_USD),
        "first_wave": _summary(wave1, after1),
        "retry_wave": _summary(wave2, after2["spent"]),
        "left_reserved": after2["reserved"],
        "audit_problems": problems,
    }


def _dispatched(vendor: TraceVendor, call: Call) -> bool:
    return any(c.subject == call.subject for c in vendor.ledger.calls)
