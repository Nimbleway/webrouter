"""Mid-transaction failure: a crash at any point leaves the ledger as if the call never ran."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from tests.gateway.accounting.admission import Outcome, reserve
from tests.gateway.accounting.audit import audit, window
from tests.gateway.accounting.conftest import Store
from tests.gateway.accounting.db import Db
from tests.gateway.accounting.schema import ensure_window
from tests.gateway.accounting.settlement import settle

CENT = 10_000
LEASE = 10**12


class Crash(Exception):
    """The process dies at this point in the transaction."""


def _crash_at(point: str) -> Callable[[str], None]:
    def fault(reached: str) -> None:
        if reached == point:
            raise Crash(point)

    return fault


def _kill_at(store: Store, victim: Db, point: str) -> Callable[[str], None]:
    """Cut the victim's connection at ``point``, as a killed replica would, so its next statement fails."""
    if store.dialect == "postgres":
        (pid,) = victim.rows("SELECT pg_backend_pid()")[0]

    def fault(reached: str) -> None:
        if reached != point:
            return
        if store.dialect == "postgres":
            store.db.rows("SELECT pg_terminate_backend(?)", (pid,))
        else:
            victim.conn.close()

    return fault


@pytest.mark.parametrize("point", ["after_lock", "after_hold_row", "after_window_update"])
def test_a_crash_while_reserving_holds_nothing_and_the_retry_holds_once(store: Store, point: str) -> None:
    team = ensure_window(store.db, "team", "day", 100 * CENT)

    with pytest.raises(Crash):
        reserve(store.db, "r", [team], 30 * CENT, lease_until=LEASE, fault=_crash_at(point))

    assert window(store.db, team)["reserved"] == 0
    assert store.db.rows("SELECT id FROM budget_reservations") == []
    assert reserve(store.db, "r", [team], 30 * CENT, lease_until=LEASE) is Outcome.ADMITTED
    assert window(store.db, team)["reserved"] == 30 * CENT
    assert audit(store.db) == []


@pytest.mark.parametrize("point", ["after_state_change", "after_window_update"])
def test_a_crash_while_settling_keeps_the_hold_and_the_retry_settles_once(store: Store, point: str) -> None:
    team = ensure_window(store.db, "team", "day", 100 * CENT)
    reserve(store.db, "r", [team], 30 * CENT, lease_until=LEASE)

    with pytest.raises(Crash):
        settle(store.db, "r", 45 * CENT, fault=_crash_at(point))

    assert window(store.db, team) == {"spent": 0, "reserved": 30 * CENT, "overage": 0}
    assert store.db.rows("SELECT state FROM budget_reservations") == [("held",)]
    assert settle(store.db, "r", 45 * CENT)
    assert not settle(store.db, "r", 45 * CENT)
    assert window(store.db, team) == {"spent": 45 * CENT, "reserved": 0, "overage": 15 * CENT}
    assert audit(store.db) == []


@pytest.mark.parametrize("point", ["after_lock", "after_window_update"])
def test_a_connection_killed_mid_reserve_rolls_back_and_frees_its_locks(store: Store, point: str) -> None:
    team = ensure_window(store.db, "team", "day", 100 * CENT)
    victim = store.connect()

    with pytest.raises(Exception):  # noqa: B017 -- each driver raises its own error for a dead connection
        reserve(victim, "dead", [team], 30 * CENT, lease_until=LEASE, fault=_kill_at(store, victim, point))

    assert window(store.db, team)["reserved"] == 0
    assert reserve(store.connect(), "alive", [team], 100 * CENT, lease_until=LEASE) is Outcome.ADMITTED
    assert audit(store.db) == []


def test_a_connection_killed_mid_settle_leaves_the_hold_for_recovery(store: Store) -> None:
    team = ensure_window(store.db, "team", "day", 100 * CENT)
    reserve(store.db, "r", [team], 30 * CENT, lease_until=LEASE)
    victim = store.connect()

    with pytest.raises(Exception):  # noqa: B017 -- each driver raises its own error for a dead connection
        settle(victim, "r", 30 * CENT, fault=_kill_at(store, victim, "after_window_update"))

    assert window(store.db, team) == {"spent": 0, "reserved": 30 * CENT, "overage": 0}
    assert settle(store.connect(), "r", 30 * CENT)
    assert audit(store.db) == []
