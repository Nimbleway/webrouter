"""Growing a hold still held checks room for the difference only, keeps its id, and refuses anything else."""

from __future__ import annotations

import importlib

import pytest

from tests.gateway.accounting.db import Store
from tests.gateway.accounting.schema import ensure_window
from web_router_gateway import budgets
from web_router_gateway.budgets import Outcome

LATER = 10**12
LEDGER = importlib.import_module("web_router_gateway.budgets.reserve")  # the package exports a function by this name


def _held(store: Store, window: int) -> tuple[int, list[tuple[str, int, str]]]:
    reserved = store.db.rows(f"SELECT reserved_micros FROM budget_windows WHERE id = {window}")[0][0]
    rows = store.db.rows("SELECT id, amount_micros, state FROM budget_reservations ORDER BY id")
    return int(reserved), [(str(one[0]), int(one[1]), str(one[2])) for one in rows]


def test_a_hold_grows_into_room_that_could_not_take_a_second_hold_beside_it(store: Store) -> None:
    window = ensure_window(store.db, "key", "day", 2500)
    budgets.reserve(store.db.connection, "rid", [window], 1000, expires_at=LATER)
    beside = budgets.reserve(store.db.connection, "rid:1", [window], 2000, expires_at=LATER)
    grown = budgets.grow(store.db.connection, "rid", 2000, expires_at=LATER + 60)
    assert (beside.outcome, grown.outcome) == (Outcome.TEMPORARILY_RESERVED, Outcome.ADMITTED)
    assert _held(store, window) == (2000, [("rid", 2000, "held")])
    assert store.db.rows("SELECT expires_at FROM budget_reservations")[0][0] == LATER + 60  # renewed as it grew


@pytest.mark.parametrize(
    ("limit", "other", "outcome"), [(1500, 0, "budget_exceeded"), (2500, 1000, "budget_temporarily")]
)
def test_a_hold_with_no_room_to_grow_is_refused_and_left_as_it_was(
    store: Store, limit: int, other: int, outcome: str
) -> None:
    window = ensure_window(store.db, "key", "day", limit)
    budgets.reserve(store.db.connection, "rid", [window], 1000, expires_at=LATER)
    if other:
        budgets.reserve(store.db.connection, "another", [window], other, expires_at=LATER)
    refused = budgets.grow(store.db.connection, "rid", 2000, expires_at=LATER)
    assert refused.outcome.value.startswith(outcome)
    assert _held(store, window)[0] == 1000 + other


@pytest.mark.parametrize("ended", ["settle", "release", "already"])
def test_a_hold_no_longer_held_or_already_as_large_does_not_grow(store: Store, ended: str) -> None:
    window = ensure_window(store.db, "key", "day", 5000)
    budgets.reserve(store.db.connection, "rid", [window], 1000, expires_at=LATER)
    if ended == "settle":
        budgets.settle(store.db.connection, "rid", 700)
    elif ended == "release":
        budgets.release(store.db.connection, "rid")
    before = _held(store, window)
    with pytest.raises(LookupError, match="cannot grow"):
        budgets.grow(store.db.connection, "rid", 1000 if ended == "already" else 2000, expires_at=LATER)
    assert _held(store, window) == before


def test_a_hold_that_changed_under_the_grow_leaves_the_windows_as_they_were(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = ensure_window(store.db, "key", "day", 5000)
    budgets.reserve(store.db.connection, "rid", [window], 1000, expires_at=LATER)
    monkeypatch.setattr(LEDGER, "claimed", lambda *_: False)
    with pytest.raises(LookupError, match="cannot grow"):
        budgets.grow(store.db.connection, "rid", 2000, expires_at=LATER)
    assert _held(store, window) == (1000, [("rid", 1000, "held")])
