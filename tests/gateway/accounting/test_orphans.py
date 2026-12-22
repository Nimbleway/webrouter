"""Orphan recovery: an abandoned hold is charged at its estimate once, then corrected once."""

from __future__ import annotations

from tests.gateway.accounting.admission import reserve
from tests.gateway.accounting.audit import audit, window
from tests.gateway.accounting.concurrency import contend
from tests.gateway.accounting.conftest import Store
from tests.gateway.accounting.schema import ensure_window
from tests.gateway.accounting.settlement import ORPHAN_GRACE_SECONDS, post_verified, recover_orphans, renew, settle

CENT = 10_000
NOW = 1_000_000


def _flags(store: Store, reservation_id: str) -> tuple[str, int, int]:
    (row,) = store.db.rows("SELECT state, assumed, verified FROM budget_reservations WHERE id = ?", (reservation_id,))
    return str(row[0]), int(row[1]), int(row[2])


def test_only_holds_past_their_lease_and_grace_are_recovered(store: Store) -> None:
    team = ensure_window(store.db, "team", "day", 100 * CENT)
    reserve(store.db, "orphan", [team], 30 * CENT, lease_until=NOW - ORPHAN_GRACE_SECONDS - 1)
    reserve(store.db, "in_grace", [team], 20 * CENT, lease_until=NOW - ORPHAN_GRACE_SECONDS)
    reserve(store.db, "renewed", [team], 10 * CENT, lease_until=NOW - 3600)
    assert renew(store.db, "renewed", NOW + 3600)

    assert recover_orphans(store.db, NOW) == ["orphan"]

    assert not renew(store.db, "orphan", NOW + 3600)  # a late renewal never brings a recovered hold back
    assert _flags(store, "orphan") == ("settled", 1, 0)
    assert window(store.db, team) == {"spent": 30 * CENT, "reserved": 30 * CENT, "overage": 0}
    assert recover_orphans(store.db, NOW) == []
    assert audit(store.db) == []


def test_a_settled_hold_is_never_recovered(store: Store) -> None:
    team = ensure_window(store.db, "team", "day", 100 * CENT)
    reserve(store.db, "r", [team], 30 * CENT, lease_until=0)
    assert settle(store.db, "r", 10 * CENT)

    assert recover_orphans(store.db, NOW) == []
    assert not renew(store.db, "r", NOW)


def test_a_verified_charge_above_the_estimate_posts_once_as_overage(store: Store) -> None:
    day = ensure_window(store.db, "team", "day", 100 * CENT)
    month = ensure_window(store.db, "team", "month", 1000 * CENT)
    reserve(store.db, "r", [day, month], 30 * CENT, lease_until=0)
    recover_orphans(store.db, NOW)

    assert post_verified(store.db, "r", 42 * CENT)
    assert not post_verified(store.db, "r", 99 * CENT)

    for window_id in (day, month):
        assert window(store.db, window_id) == {"spent": 42 * CENT, "reserved": 0, "overage": 12 * CENT}
    assert _flags(store, "r") == ("settled", 1, 1)
    assert audit(store.db) == []


def test_a_verified_charge_below_the_estimate_gives_the_difference_back(store: Store) -> None:
    team = ensure_window(store.db, "team", "day", 100 * CENT)
    reserve(store.db, "r", [team], 30 * CENT, lease_until=0)
    recover_orphans(store.db, NOW)

    assert post_verified(store.db, "r", 5 * CENT)

    assert window(store.db, team) == {"spent": 5 * CENT, "reserved": 0, "overage": 0}
    assert audit(store.db) == []


def test_a_verified_difference_is_only_for_assumed_settlements(store: Store) -> None:
    team = ensure_window(store.db, "team", "day", 100 * CENT)
    reserve(store.db, "r", [team], 30 * CENT, lease_until=0)
    assert settle(store.db, "r", 30 * CENT)

    assert not post_verified(store.db, "r", 50 * CENT)


def test_two_recoverers_racing_charge_each_orphan_once(store: Store) -> None:
    team = ensure_window(store.db, "team", "day", 1000 * CENT)
    for index in range(30):
        reserve(store.db, f"r{index:02}", [team], 10 * CENT, lease_until=0)

    claimed = contend(store.connect, 4, lambda db, _: recover_orphans(db, NOW))

    assert sorted(rid for batch in claimed for rid in batch) == [f"r{index:02}" for index in range(30)]
    assert window(store.db, team) == {"spent": 300 * CENT, "reserved": 0, "overage": 0}
    assert audit(store.db) == []
