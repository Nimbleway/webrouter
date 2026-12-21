"""Settlement: once per hold, into the windows it reserved in, with overage kept explicit."""

from __future__ import annotations

from decimal import Decimal

import pytest

from tests.gateway.accounting.admission import Outcome, reserve
from tests.gateway.accounting.audit import audit, window
from tests.gateway.accounting.concurrency import contend
from tests.gateway.accounting.conftest import Store
from tests.gateway.accounting.schema import ensure_window, estimate_micros, settled_micros
from tests.gateway.accounting.settlement import post_verified, release, settle

CENT = 10_000
LEASE = 10**12


def _events(store: Store, reservation_id: str) -> tuple[int, int]:
    """How many spend events and outbox rows the reservation posted."""
    counts = [
        store.db.rows(f"SELECT COUNT(*) FROM {table} WHERE reservation_id = ?", (reservation_id,))[0][0]
        for table in ("spend_events", "outbox")
    ]
    return int(counts[0]), int(counts[1])


def test_a_duplicate_settle_does_nothing(store: Store) -> None:
    team = ensure_window(store.db, "team", "day", 100 * CENT)
    reserve(store.db, "r", [team], 30 * CENT, lease_until=LEASE)

    assert settle(store.db, "r", 20 * CENT)
    assert not settle(store.db, "r", 20 * CENT)
    assert not settle(store.db, "r", 90 * CENT)

    assert window(store.db, team) == {"spent": 20 * CENT, "reserved": 0, "overage": 0}
    assert _events(store, "r") == (1, 1)
    assert audit(store.db) == []


def test_racing_duplicate_settles_post_once(store: Store) -> None:
    team = ensure_window(store.db, "team", "day", 100 * CENT)
    reserve(store.db, "r", [team], 30 * CENT, lease_until=LEASE)

    posted = contend(store.connect, 20, lambda db, _: settle(db, "r", 25 * CENT))

    assert posted.count(True) == 1
    assert window(store.db, team) == {"spent": 25 * CENT, "reserved": 0, "overage": 0}
    assert _events(store, "r") == (1, 1)


def test_two_above_hold_charges_accumulate_explicit_overage(store: Store) -> None:
    team = ensure_window(store.db, "team", "day", 100 * CENT)
    reserve(store.db, "a", [team], 40 * CENT, lease_until=LEASE)
    reserve(store.db, "b", [team], 40 * CENT, lease_until=LEASE)

    assert settle(store.db, "a", 55 * CENT)
    assert settle(store.db, "b", 70 * CENT)

    assert window(store.db, team) == {"spent": 125 * CENT, "reserved": 0, "overage": 45 * CENT}
    assert reserve(store.db, "c", [team], CENT, lease_until=LEASE) is Outcome.BUDGET_EXCEEDED
    assert audit(store.db) == []


def test_concurrent_above_hold_charges_sum_their_overage(store: Store) -> None:
    team = ensure_window(store.db, "team", "day", 1000 * CENT)
    for index in range(40):
        reserve(store.db, f"r{index}", [team], 10 * CENT, lease_until=LEASE)

    contend(store.connect, 40, lambda db, index: settle(db, f"r{index}", (10 + index % 3) * CENT))

    assert window(store.db, team)["overage"] == sum(index % 3 for index in range(40)) * CENT
    assert audit(store.db) == []


def test_a_hold_settles_into_its_own_windows_after_a_new_one_starts(store: Store) -> None:
    today = ensure_window(store.db, "team", "2026-12-18", 100 * CENT)
    month = ensure_window(store.db, "team", "2026-12", 1000 * CENT)
    reserve(store.db, "r", [today, month], 30 * CENT, lease_until=LEASE)
    tomorrow = ensure_window(store.db, "team", "2026-12-19", 100 * CENT)

    assert settle(store.db, "r", 25 * CENT)

    assert window(store.db, today)["spent"] == window(store.db, month)["spent"] == 25 * CENT
    assert window(store.db, tomorrow)["spent"] == 0


def test_release_returns_the_hold_once_and_never_after_settlement(store: Store) -> None:
    team = ensure_window(store.db, "team", "day", 100 * CENT)
    reserve(store.db, "freed", [team], 30 * CENT, lease_until=LEASE)
    reserve(store.db, "paid", [team], 30 * CENT, lease_until=LEASE)

    assert release(store.db, "freed")
    assert not release(store.db, "freed")
    assert settle(store.db, "paid", 30 * CENT)
    assert not release(store.db, "paid")
    assert not settle(store.db, "freed", 30 * CENT)

    assert window(store.db, team) == {"spent": 30 * CENT, "reserved": 0, "overage": 0}
    assert audit(store.db) == []


def test_a_negative_charge_is_refused_before_touching_the_ledger(store: Store) -> None:
    team = ensure_window(store.db, "team", "day", 100 * CENT)
    reserve(store.db, "r", [team], 30 * CENT, lease_until=LEASE)

    with pytest.raises(ValueError, match="negative"):
        settle(store.db, "r", -CENT)
    with pytest.raises(ValueError, match="negative"):
        post_verified(store.db, "r", -CENT)

    assert window(store.db, team) == {"spent": 0, "reserved": 30 * CENT, "overage": 0}


def test_the_audit_reports_an_event_without_its_outbox_row_and_an_outbox_row_without_its_event(store: Store) -> None:
    team = ensure_window(store.db, "team", "day", 100 * CENT)
    reserve(store.db, "r", [team], 30 * CENT, lease_until=LEASE)
    settle(store.db, "r", 20 * CENT)
    assert audit(store.db) == []

    with store.db.transaction():
        store.db.execute("DELETE FROM outbox WHERE reservation_id = 'r'")
        store.db.execute("INSERT INTO outbox (reservation_id, kind) VALUES ('r', 'release')")

    assert audit(store.db) == [
        "release of r: 0 spend events but 1 outbox rows",
        "settle of r: 1 spend events but 0 outbox rows",
    ]


def test_ensure_window_is_idempotent(store: Store) -> None:
    assert ensure_window(store.db, "team", "day", 100) == ensure_window(store.db, "team", "day", 999)


def test_estimates_round_up_and_settlements_round_to_nearest() -> None:
    assert estimate_micros(Decimal("0.0000001")) == 1
    assert estimate_micros(Decimal("0.0025")) == 2500
    assert settled_micros(Decimal("0.0000004")) == 0
    assert settled_micros(Decimal("0.0000005")) == 1
