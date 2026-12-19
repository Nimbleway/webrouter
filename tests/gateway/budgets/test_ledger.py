"""The budget store's own contract, on both stores: what a refusal says, and what rolls back together."""

from __future__ import annotations

import pytest
from sqlalchemy import Connection

from tests.gateway.accounting.audit import audit, window
from tests.gateway.accounting.db import Store
from tests.gateway.accounting.schema import ensure_window, record
from web_router_gateway import budgets
from web_router_gateway.budgets import Outcome, SpendEvent, SpendKind

NOW = 1_000_000


class SinkFailed(Exception):
    pass


def _fail(_connection: Connection, _posting: SpendEvent) -> None:
    raise SinkFailed


def _state(store: Store, reservation_id: str) -> str:
    return str(store.db.rows("SELECT state FROM budget_reservations WHERE id = ?", (reservation_id,))[0][0])


def _money(store: Store, window_id: int) -> tuple[int, int, int]:
    """Spent, reserved and overage of one window."""
    money = window(store.db, window_id)
    return money["spent"], money["reserved"], money["overage"]


def test_a_429_waits_for_the_first_blocking_hold_to_expire(store: Store) -> None:
    team = ensure_window(store.db, "team", "day", 100)
    connection = store.db.connection
    assert budgets.reserve(connection, "late", [team], 50, expires_at=NOW + 20).outcome is Outcome.ADMITTED
    assert budgets.reserve(connection, "soon", [team], 40, expires_at=NOW + 4).outcome is Outcome.ADMITTED
    refused = budgets.reserve(connection, "next", [team], 20, expires_at=NOW + 60, now=NOW)
    assert refused == budgets.Admission(Outcome.TEMPORARILY_RESERVED, retry_after=4)


def test_retry_after_only_counts_holds_in_the_window_that_blocks(store: Store) -> None:
    team, other = ensure_window(store.db, "team", "day", 100), ensure_window(store.db, "other", "day", 1000)
    connection = store.db.connection
    assert budgets.reserve(connection, "other", [other], 10, expires_at=NOW + 2).outcome is Outcome.ADMITTED
    assert budgets.reserve(connection, "team", [team, other], 90, expires_at=NOW + 9).outcome is Outcome.ADMITTED
    refused = budgets.reserve(connection, "next", [team, other], 20, expires_at=NOW + 60, now=NOW)
    assert refused.retry_after == 9


def test_a_402_carries_no_retry_after(store: Store) -> None:
    team = ensure_window(store.db, "team", "day", 100)
    connection = store.db.connection
    assert budgets.reserve(connection, "first", [team], 80, expires_at=NOW).outcome is Outcome.ADMITTED
    assert budgets.settle(connection, "first", 80)
    assert budgets.reserve(connection, "next", [team], 30, expires_at=NOW, now=NOW) == budgets.Admission(
        Outcome.BUDGET_EXCEEDED
    )


@pytest.mark.parametrize("amount", [0, -1])
def test_a_hold_must_be_positive(store: Store, amount: int) -> None:
    team = ensure_window(store.db, "team", "day", 100)
    with pytest.raises(ValueError, match="positive"):
        budgets.reserve(store.db.connection, "bad", [team], amount, expires_at=NOW)
    assert _money(store, team) == (0, 0, 0)


def test_a_failed_spend_record_rolls_the_settlement_back(store: Store) -> None:
    team = ensure_window(store.db, "team", "day", 100)
    connection = store.db.connection
    budgets.reserve(connection, "r", [team], 40, expires_at=NOW)
    with pytest.raises(SinkFailed):
        budgets.settle(connection, "r", 30, sink=_fail)
    assert (_state(store, "r"), _money(store, team)) == ("held", (0, 40, 0))
    assert budgets.settle(connection, "r", 30, sink=record)
    assert _money(store, team) == (30, 0, 0)
    assert audit(store.db) == []


def test_a_failed_spend_record_rolls_an_orphan_charge_back(store: Store) -> None:
    team = ensure_window(store.db, "team", "day", 100)
    connection = store.db.connection
    budgets.reserve(connection, "r", [team], 40, expires_at=NOW)
    with pytest.raises(SinkFailed):
        budgets.recover_orphans(connection, NOW + 61, sink=_fail)
    assert (_state(store, "r"), _money(store, team)) == ("held", (0, 40, 0))


def test_each_posting_reaches_the_sink_once_with_the_hold_windows(store: Store) -> None:
    team, key = ensure_window(store.db, "team", "day", 100), ensure_window(store.db, "key", "day", 100)
    connection, seen = store.db.connection, []
    budgets.reserve(connection, "r", [key, team], 40, expires_at=NOW)
    budgets.settle(connection, "r", 30, sink=lambda _c, posting: seen.append(posting))
    budgets.settle(connection, "r", 30, sink=lambda _c, posting: seen.append(posting))
    assert seen == [SpendEvent("r", SpendKind.SETTLE, 30, tuple(sorted((team, key))))]


def test_an_orphan_still_owned_by_a_job_stays_held(store: Store) -> None:
    team = ensure_window(store.db, "team", "day", 100)
    connection = store.db.connection
    budgets.reserve(connection, "owned", [team], 40, expires_at=NOW)
    budgets.reserve(connection, "lost", [team], 20, expires_at=NOW)
    recovered = budgets.recover_orphans(connection, NOW + 61, still_active=lambda rid: rid == "owned")
    assert recovered == ["lost"]
    assert (_state(store, "owned"), _money(store, team)) == ("held", (20, 40, 0))


def test_renewing_moves_the_expiry_only_while_held(store: Store) -> None:
    team = ensure_window(store.db, "team", "day", 100)
    connection = store.db.connection
    budgets.reserve(connection, "r", [team], 40, expires_at=NOW)
    assert budgets.renew(connection, "r", NOW + 500)
    assert budgets.recover_orphans(connection, NOW + 61) == []
    budgets.release(connection, "r")
    assert not budgets.renew(connection, "r", NOW + 900)


def test_retry_after_ignores_settled_holds_and_soft_windows(store: Store) -> None:
    team, soft = ensure_window(store.db, "team", "day", 100), ensure_window(store.db, "soft", "day", 10, hard=False)
    connection = store.db.connection
    budgets.reserve(connection, "done", [team], 10, expires_at=NOW + 1)
    budgets.settle(connection, "done", 10)
    budgets.reserve(connection, "loose", [soft], 50, expires_at=NOW + 2)
    budgets.reserve(connection, "open", [team, soft], 80, expires_at=NOW + 8)
    assert budgets.reserve(connection, "next", [team, soft], 20, expires_at=NOW, now=NOW).retry_after == 8


def test_orphans_wait_out_a_full_minute_past_expiry(store: Store) -> None:
    team = ensure_window(store.db, "team", "day", 100)
    budgets.reserve(store.db.connection, "r", [team], 40, expires_at=NOW)
    assert budgets.recover_orphans(store.db.connection, NOW + 60) == []
    assert budgets.recover_orphans(store.db.connection, NOW + 61) == ["r"]


def test_ownership_is_asked_only_about_expired_holds(store: Store) -> None:
    team = ensure_window(store.db, "team", "day", 100)
    connection, asked = store.db.connection, []
    budgets.reserve(connection, "fresh", [team], 10, expires_at=NOW + 500)
    budgets.reserve(connection, "stale", [team], 10, expires_at=NOW)
    budgets.recover_orphans(connection, NOW + 61, still_active=lambda rid: asked.append(rid) or False)
    assert asked == ["stale"]


def test_a_hold_renewed_while_recovery_runs_stays_held(store: Store) -> None:
    team = ensure_window(store.db, "team", "day", 100)
    budgets.reserve(store.db.connection, "r", [team], 40, expires_at=NOW)
    owner = store.connect()

    def renewed_meanwhile(reservation_id: str) -> bool:
        assert budgets.renew(owner.connection, reservation_id, NOW + 500)
        return False

    assert budgets.recover_orphans(store.db.connection, NOW + 61, still_active=renewed_meanwhile) == []
    assert (_state(store, "r"), _money(store, team)) == ("held", (0, 40, 0))
