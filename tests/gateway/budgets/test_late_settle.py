"""A settle or release that arrives after recovery charged the hold corrects that charge, once."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from tests.gateway.accounting.admission import reserve
from tests.gateway.accounting.audit import audit, window
from tests.gateway.accounting.db import Store
from tests.gateway.accounting.schema import ensure_window
from tests.gateway.accounting.settlement import post_verified, recover_orphans, release, settle

CENT = 10_000
NOW = 1_000_000


def _flags(store: Store, reservation_id: str) -> tuple[str, int, int, int]:
    query = "SELECT state, assumed, verified, actual_micros FROM budget_reservations WHERE id = ?"
    (row,) = store.db.rows(query, (reservation_id,))
    return str(row[0]), int(row[1]), int(row[2]), int(row[3])


def _events(store: Store) -> list[tuple[str, int]]:
    return [
        (str(kind), int(amount))
        for kind, amount in store.db.rows("SELECT kind, amount_micros FROM spend_events ORDER BY kind")
    ]


def _recovered(store: Store) -> int:
    team = ensure_window(store.db, "team", "day", 100 * CENT)
    reserve(store.db, "r", [team], 30 * CENT, lease_until=0)
    assert recover_orphans(store.db, NOW) == ["r"]
    return team


@pytest.mark.parametrize(
    ("late", "spent", "overage"),
    [
        (lambda store: settle(store.db, "r", 5 * CENT), 5 * CENT, 0),
        (lambda store: settle(store.db, "r", 42 * CENT), 42 * CENT, 12 * CENT),
        (lambda store: release(store.db, "r"), 0, 0),
    ],
    ids=["actual_below_estimate", "actual_above_estimate", "release"],
)
def test_a_late_settle_or_release_corrects_the_assumed_charge_once(
    store: Store, late: Callable[[Store], bool], spent: int, overage: int
) -> None:
    team = _recovered(store)

    assert late(store)
    assert not late(store)
    assert not settle(store.db, "r", 99 * CENT)
    assert not post_verified(store.db, "r", 99 * CENT)

    assert window(store.db, team) == {"spent": spent, "reserved": 0, "overage": overage}
    assert _flags(store, "r") == ("settled", 1, 1, spent)
    assert _events(store) == [("settle", 30 * CENT), ("verify", spent - 30 * CENT)]
    assert audit(store.db) == []


def test_a_true_replay_of_a_settled_hold_changes_nothing(store: Store) -> None:
    team = ensure_window(store.db, "team", "day", 100 * CENT)
    reserve(store.db, "r", [team], 30 * CENT, lease_until=0)

    assert settle(store.db, "r", 10 * CENT)
    assert not settle(store.db, "r", 10 * CENT)
    assert not settle(store.db, "r", 25 * CENT)
    assert not release(store.db, "r")

    assert window(store.db, team) == {"spent": 10 * CENT, "reserved": 0, "overage": 0}
    assert _flags(store, "r") == ("settled", 0, 0, 10 * CENT)
    assert audit(store.db) == []


def test_a_normal_settlement_is_neither_assumed_nor_verified(store: Store) -> None:
    team = ensure_window(store.db, "team", "day", 100 * CENT)
    reserve(store.db, "r", [team], 30 * CENT, lease_until=NOW + 3600)

    assert settle(store.db, "r", 20 * CENT)
    assert recover_orphans(store.db, NOW + 7200) == []

    assert window(store.db, team) == {"spent": 20 * CENT, "reserved": 0, "overage": 0}
    assert _flags(store, "r") == ("settled", 0, 0, 20 * CENT)
    assert audit(store.db) == []
