"""Reserve a hold in one transaction, or refuse it before anything is dispatched.

Every applicable window is locked in ascending id order (PostgreSQL), or under
SQLite's single write lock, before the hold is checked, so two callers can never
both see the same free funds. A refusal changes nothing.
"""

from __future__ import annotations

import enum
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from tests.gateway.accounting.db import Db

Fault = Callable[[str], None] | None
"""Called at named points inside a transaction; raising there simulates a crash."""


class Outcome(enum.Enum):
    ADMITTED = 200
    BUDGET_EXCEEDED = 402
    """Even with no holds outstanding, a hard window has no room: permanent."""
    TEMPORARILY_RESERVED = 429
    """Outstanding holds take the room; retryable once some settle or release."""
    REPLAYED = 409
    """The reservation id already exists: nothing new is held, so nothing new may be dispatched."""


@dataclass(frozen=True)
class Window:
    id: int
    limit: int
    hard: bool
    spent: int
    reserved: int
    overage: int


def hit(fault: Fault, point: str) -> None:
    if fault is not None:
        fault(point)


def lock_windows(db: Db, window_ids: Sequence[int]) -> list[Window]:
    """Lock the windows in stable id order and return them; unknown ids are an error."""
    ids = sorted(set(window_ids))
    if not ids:
        raise ValueError("a reservation needs at least one window")
    marks = ", ".join("?" for _ in ids)
    # PostgreSQL locks each window row; SQLite already holds the database write lock from BEGIN IMMEDIATE.
    lock = " FOR UPDATE" if db.dialect == "postgres" else ""
    found = db.execute(
        f"SELECT id, limit_micros, hard, spent, reserved, overage FROM budget_windows"
        f" WHERE id IN ({marks}) ORDER BY id{lock}",
        ids,
    ).fetchall()
    if len(found) != len(ids):
        raise ValueError(f"unknown window among {ids}")
    return [Window(int(r[0]), int(r[1]), bool(r[2]), int(r[3]), int(r[4]), int(r[5])) for r in found]


def classify(windows: Sequence[Window], amount: int) -> Outcome:
    """A permanent shortfall in any hard window wins over a temporary one; soft windows never block."""
    hard = [w for w in windows if w.hard]
    if any(w.spent + amount > w.limit for w in hard):
        return Outcome.BUDGET_EXCEEDED
    if any(w.spent + w.reserved + amount > w.limit for w in hard):
        return Outcome.TEMPORARILY_RESERVED
    return Outcome.ADMITTED


def reserve(
    db: Db,
    reservation_id: str,
    window_ids: Sequence[int],
    amount: int,
    *,
    lease_until: int,
    fault: Fault = None,
) -> Outcome:
    """Hold ``amount`` in every window, or refuse.

    A replayed ``reservation_id`` holds nothing new and returns ``REPLAYED``: the
    caller returns the original call's result or handle and never dispatches again.
    """
    with db.transaction():
        windows = lock_windows(db, window_ids)
        hit(fault, "after_lock")
        if db.execute("SELECT 1 FROM reservations WHERE id = ?", (reservation_id,)).fetchall():
            return Outcome.REPLAYED
        outcome = classify(windows, amount)
        if outcome is not Outcome.ADMITTED:
            return outcome
        db.execute(
            "INSERT INTO reservations (id, amount, state, lease_until) VALUES (?, ?, 'held', ?)",
            (reservation_id, amount, lease_until),
        )
        for window in windows:
            db.execute(
                "INSERT INTO reservation_windows (reservation_id, window_id) VALUES (?, ?)",
                (reservation_id, window.id),
            )
        hit(fault, "after_hold_row")
        for window in windows:
            db.execute("UPDATE budget_windows SET reserved = reserved + ? WHERE id = ?", (amount, window.id))
        hit(fault, "after_window_update")
    return Outcome.ADMITTED
