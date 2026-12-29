"""Admission: concurrent contenders never share funds, and refusals say whether to retry."""

from __future__ import annotations

import threading

import pytest

from tests.gateway.accounting.admission import Outcome, reserve
from tests.gateway.accounting.audit import audit, window
from tests.gateway.accounting.concurrency import contend
from tests.gateway.accounting.conftest import Store
from tests.gateway.accounting.schema import ensure_window
from tests.gateway.accounting.settlement import settle

CENT = 10_000
LEASE = 10**12


def test_two_hundred_contenders_with_room_for_fifty_start_exactly_fifty(store: Store) -> None:
    cost = 20 * CENT
    team = ensure_window(store.db, "team", "2026-12-18", 50 * cost)
    vendor_calls: list[int] = []
    lock = threading.Lock()

    def contender(db, index: int) -> Outcome:
        outcome = reserve(db, f"r{index}", [team], cost, lease_until=LEASE)
        if outcome is Outcome.ADMITTED:
            with lock:
                vendor_calls.append(index)
        return outcome

    outcomes = contend(store.connect, 200, contender)

    assert outcomes.count(Outcome.ADMITTED) == len(vendor_calls) == 50
    assert outcomes.count(Outcome.TEMPORARILY_RESERVED) == 150
    assert window(store.db, team) == {"spent": 0, "reserved": 50 * cost, "overage": 0}
    for index in vendor_calls:
        assert settle(store.db, f"r{index}", cost)
    assert window(store.db, team) == {"spent": 50 * cost, "reserved": 0, "overage": 0}
    assert reserve(store.db, "late", [team], cost, lease_until=LEASE) is Outcome.BUDGET_EXCEEDED
    assert audit(store.db) == []


def test_outstanding_holds_refuse_with_429_until_settlements_free_room(store: Store) -> None:
    ten_dollars = ensure_window(store.db, "team", "day", 1000 * CENT)
    for index in range(20):
        assert reserve(store.db, f"r{index}", [ten_dollars], 50 * CENT, lease_until=LEASE) is Outcome.ADMITTED

    assert reserve(store.db, "r20", [ten_dollars], 50 * CENT, lease_until=LEASE) is Outcome.TEMPORARILY_RESERVED
    assert settle(store.db, "r0", CENT)
    assert settle(store.db, "r1", CENT)

    # $9.00 still held and $0.02 spent leave $0.98: the same request now fits.
    assert reserve(store.db, "r20", [ten_dollars], 50 * CENT, lease_until=LEASE) is Outcome.ADMITTED
    assert audit(store.db) == []


def test_a_window_already_spent_refuses_with_402(store: Store) -> None:
    ten_dollars = ensure_window(store.db, "team", "day", 1000 * CENT)
    assert reserve(store.db, "spend", [ten_dollars], 951 * CENT, lease_until=LEASE) is Outcome.ADMITTED
    assert settle(store.db, "spend", 951 * CENT)

    assert reserve(store.db, "next", [ten_dollars], 50 * CENT, lease_until=LEASE) is Outcome.BUDGET_EXCEEDED


def test_a_permanent_shortfall_in_any_window_wins_over_temporary_holds(store: Store) -> None:
    day = ensure_window(store.db, "team", "day", 1000 * CENT)
    month = ensure_window(store.db, "team", "month", 40 * CENT)
    for index in range(20):
        assert reserve(store.db, f"r{index}", [day], 50 * CENT, lease_until=LEASE) is Outcome.ADMITTED

    assert reserve(store.db, "both", [month, day], 50 * CENT, lease_until=LEASE) is Outcome.BUDGET_EXCEEDED
    assert window(store.db, month)["reserved"] == 0


def test_a_soft_window_never_blocks(store: Store) -> None:
    soft = ensure_window(store.db, "team", "alerts", CENT, hard=False)
    assert reserve(store.db, "r", [soft], 50 * CENT, lease_until=LEASE) is Outcome.ADMITTED


def test_a_replayed_reservation_holds_nothing_new_even_after_settling(store: Store) -> None:
    team = ensure_window(store.db, "team", "day", 100 * CENT)
    assert reserve(store.db, "same", [team], 30 * CENT, lease_until=LEASE) is Outcome.ADMITTED
    assert reserve(store.db, "same", [team], 30 * CENT, lease_until=LEASE) is Outcome.REPLAYED
    assert settle(store.db, "same", 30 * CENT)
    assert reserve(store.db, "same", [team], 30 * CENT, lease_until=LEASE) is Outcome.REPLAYED

    assert window(store.db, team) == {"spent": 30 * CENT, "reserved": 0, "overage": 0}


def test_concurrent_replays_of_one_reservation_hold_once(store: Store) -> None:
    team = ensure_window(store.db, "team", "day", 100 * CENT)

    outcomes = contend(store.connect, 20, lambda db, _: reserve(db, "same", [team], 30 * CENT, lease_until=LEASE))

    assert outcomes.count(Outcome.ADMITTED) == 1
    assert outcomes.count(Outcome.REPLAYED) == 19
    assert window(store.db, team)["reserved"] == 30 * CENT
    assert audit(store.db) == []


def test_an_unknown_window_is_refused_without_a_hold(store: Store) -> None:
    team = ensure_window(store.db, "team", "day", 100 * CENT)
    with pytest.raises(ValueError, match="unknown window"):
        reserve(store.db, "r", [team, team + 99], CENT, lease_until=LEASE)

    assert window(store.db, team)["reserved"] == 0
