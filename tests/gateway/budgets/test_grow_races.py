"""A growing hold takes its locks in the same order as every other budget write: the hold row, then its windows.

Each test starts the grow at the one moment that matters, and waits until PostgreSQL shows it blocked.
"""

from __future__ import annotations

import importlib
import threading
import time
from collections.abc import Callable
from typing import Any

import pytest

from tests.gateway.accounting.db import Store
from tests.gateway.accounting.schema import ensure_window
from web_router_gateway import budgets

LATER = 10**12
SETTLE = importlib.import_module("web_router_gateway.budgets.settle")
RECOVERY = importlib.import_module("web_router_gateway.budgets.recovery")
LEDGER = importlib.import_module("web_router_gateway.budgets.reserve")  # the package exports a function by this name


def _blocked(store: Store) -> None:
    """Wait until another connection waits on a row lock."""
    watcher = store.connect()
    for _ in range(500):
        if watcher.rows("SELECT count(*) FROM pg_locks WHERE NOT granted")[0][0]:
            return
        time.sleep(0.01)
    pytest.fail("nothing ever waited on a lock")


def _in_thread(work: Callable[[], Any]) -> tuple[threading.Thread, list[Any]]:
    """Run ``work`` on its own thread; the list gets its result or the exception it raised."""
    out: list[Any] = []

    def run() -> None:
        try:
            out.append(work())
        except Exception as error:
            out.append(error)

    thread = threading.Thread(target=run)
    thread.start()
    return thread, out


def _ledger(store: Store, window: int) -> tuple[int, int, list[tuple[int, str]]]:
    spent, reserved = store.db.rows(f"SELECT spent_micros, reserved_micros FROM budget_windows WHERE id = {window}")[0]
    holds = store.db.rows("SELECT amount_micros, state FROM budget_reservations")
    return int(spent), int(reserved), [(int(one[0]), str(one[1])) for one in holds]


def _end(store: Store, ending: str) -> object:
    if ending == "settle":
        return budgets.settle(store.db.connection, "rid", 700)
    if ending == "release":
        return budgets.release(store.db.connection, "rid")
    return budgets.recover_orphans(store.db.connection, LATER, sink=lambda *_: None)


@pytest.mark.parametrize("store", ["postgres"], indirect=True)
@pytest.mark.parametrize(
    ("ending", "after"),
    [
        ("settle", (700, 0, [(1000, "settled")])),
        ("release", (0, 0, [(1000, "released")])),
        ("recover", (1000, 0, [(1000, "settled")])),
    ],
)
def test_a_grow_that_meets_a_hold_ending_neither_deadlocks_nor_moves_money(
    store: Store, monkeypatch: pytest.MonkeyPatch, ending: str, after: tuple[int, int, list[tuple[int, str]]]
) -> None:
    window = ensure_window(store.db, "key", "day", 5000)
    budgets.reserve(store.db.connection, "rid", [window], 1000, expires_at=0 if ending == "recover" else LATER)
    other = store.connect()
    grown: list[Any] = []
    real_move = SETTLE.move

    def move_once_the_grow_waits(*args: Any, **kwargs: Any) -> None:  # the hold row is claimed, its windows not yet
        thread, out = _in_thread(lambda: budgets.grow(other.connection, "rid", 2000, expires_at=LATER))
        grown.extend([thread, out])
        _blocked(store)
        real_move(*args, **kwargs)

    monkeypatch.setattr(RECOVERY if ending == "recover" else SETTLE, "move", move_once_the_grow_waits)
    ended = _end(store, ending)
    grown[0].join()

    assert ended in (True, ["rid"]) and isinstance(grown[1][0], LookupError)  # the ended hold no longer grows
    assert _ledger(store, window) == after


@pytest.mark.parametrize("store", ["postgres"], indirect=True)
def test_a_cancelled_call_released_while_its_hold_grows_gives_back_the_grown_hold(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = ensure_window(store.db, "key", "day", 5000)
    budgets.reserve(store.db.connection, "rid", [window], 1000, expires_at=LATER)
    other = store.connect()
    released: list[Any] = []
    real_lock = LEDGER.lock_windows

    def lock_once_the_release_waits(*args: Any) -> Any:  # the grow holds the hold row, not its windows yet
        thread, out = _in_thread(lambda: budgets.release(other.connection, "rid"))
        released.extend([thread, out])
        _blocked(store)
        return real_lock(*args)

    monkeypatch.setattr(LEDGER, "lock_windows", lock_once_the_release_waits)
    grown = budgets.grow(store.db.connection, "rid", 2000, expires_at=LATER)
    released[0].join()

    assert grown.outcome is budgets.Outcome.ADMITTED and released[1] == [True]
    assert _ledger(store, window) == (0, 0, [(2000, "released")])
