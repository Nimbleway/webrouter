"""Calls charged through the real ledger, and readers for the totals they roll up to."""

from __future__ import annotations

from datetime import UTC, date, datetime

from tests.gateway.accounting.admission import Outcome, reserve
from tests.gateway.accounting.db import Store
from tests.gateway.accounting.schema import ensure_window
from web_router_gateway import budgets
from web_router_gateway.budgets import SpendSink
from web_router_gateway.storage.events import CallRecord, sink_for
from web_router_gateway.usage import roll_up

DAY = date(2026, 12, 20)
NEXT_DAY = date(2026, 12, 21)
HOLD = 10_000
CALL = CallRecord(key_id="key_a", team_id="red", method="search", selected_backend="exa", outcome="answered")

Total = tuple[str, str, int, int, int, int]
"""Day, team, charges, spent, assumed charges and assumed spend."""


def on(day: date, call: CallRecord | None = CALL) -> SpendSink:
    """A sink that records ``call`` in the last second of ``day``, UTC."""
    at = datetime(day.year, day.month, day.day, 23, 59, 59, tzinfo=UTC)
    return sink_for(call, clock=lambda: int(at.timestamp()) * 1000)


def hold(store: Store, reservation_id: str) -> int:
    window = ensure_window(store.db, "budget", "period", 100 * HOLD)
    assert reserve(store.db, reservation_id, [window], HOLD, lease_until=0) is Outcome.ADMITTED
    return window


def charge(store: Store, reservation_id: str, micros: int, sink: SpendSink) -> None:
    hold(store, reservation_id)
    assert budgets.settle(store.db.connection, reservation_id, micros, sink=sink)


def recover(store: Store, reservation_id: str, sink: SpendSink) -> None:
    hold(store, reservation_id)
    assert budgets.recover_orphans(store.db.connection, 10**6, sink=sink) == [reservation_id]


def catch_up(store: Store, limit: int = 100) -> int:
    """Roll up until nothing is left; return how many entries were counted."""
    counted = 0
    for _ in range(20):
        batch = roll_up(store.db.connection, limit)
        if not batch:
            return counted
        counted += batch
    raise AssertionError("the roll-up never caught up")


def totals(store: Store) -> list[Total]:
    rows = store.db.rows(
        "SELECT day, team_id, SUM(charges), SUM(spent_micros), SUM(assumed_charges), SUM(assumed_micros)"
        " FROM usage_daily GROUP BY day, team_id HAVING SUM(charges) <> 0 ORDER BY day, team_id"
    )
    return [(str(day), str(team), *(int(n) for n in numbers)) for day, team, *numbers in rows]  # type: ignore[misc]
