"""Reserve a hold in one transaction, or refuse it before anything is dispatched.

Every window the hold covers is locked in ascending id order (PostgreSQL), or under SQLite's
write lock from ``BEGIN IMMEDIATE``, before the room is checked, so two callers never see the
same free funds. A refusal changes nothing. Provider I/O never runs inside this transaction.
"""

from __future__ import annotations

import time
from collections.abc import Sequence

from sqlalchemy import Connection, insert, select, update
from sqlalchemy.exc import IntegrityError

from web_router_gateway.budgets.outcomes import Admission, Checkpoint, Outcome, checkpoint, retry_after
from web_router_gateway.budgets.windows import blocking_ids, classify, earliest_expiry, lock_windows
from web_router_gateway.storage.models import budget_reservation_windows as links
from web_router_gateway.storage.models import budget_reservations as holds
from web_router_gateway.storage.models import budget_windows as windows
from web_router_gateway.storage.models.budgets import HELD

MSG_BAD_AMOUNT = "a hold must be a positive number of micro-dollars, not {amount}"


def reserve(
    connection: Connection,
    reservation_id: str,
    window_ids: Sequence[int],
    amount: int,
    *,
    expires_at: int,
    price_version: str | None = None,
    now: int | None = None,
    hook: Checkpoint = None,
) -> Admission:
    """Hold ``amount`` in every window, or refuse with 402 or 429 and hold nothing.

    ``reservation_id`` is the caller's idempotency key. A replay holds nothing new and returns
    ``REPLAYED``: the caller returns the original call's result and never dispatches again.
    ``price_version`` names the prices ``amount`` was estimated at.
    ``connection`` must have no transaction open; this call commits or rolls back its own.
    """
    if amount <= 0:
        raise ValueError(MSG_BAD_AMOUNT.format(amount=amount))
    try:
        return _admit(connection, reservation_id, window_ids, amount, expires_at, price_version, now, hook)
    except IntegrityError:
        # A concurrent replay over other windows took the id first; this attempt rolled back whole.
        with connection.begin():
            if _exists(connection, reservation_id):
                return Admission(Outcome.REPLAYED)
        raise


def _admit(
    connection: Connection,
    reservation_id: str,
    window_ids: Sequence[int],
    amount: int,
    expires_at: int,
    price_version: str | None,
    now: int | None,
    hook: Checkpoint,
) -> Admission:
    with connection.begin():
        found = lock_windows(connection, window_ids)
        checkpoint(hook, "after_lock")
        if _exists(connection, reservation_id):
            return Admission(Outcome.REPLAYED)
        outcome = classify(found, amount)
        if outcome is Outcome.TEMPORARILY_RESERVED:
            expiry = earliest_expiry(connection, blocking_ids(found, amount))
            clock = int(time.time()) if now is None else now  # read after the lock wait
            return Admission(outcome, retry_after(expiry, clock))
        if outcome is not Outcome.ADMITTED:
            return Admission(outcome)
        row = {"id": reservation_id, "amount_micros": amount, "expires_at": expires_at, "price_version": price_version}
        _hold(connection, row, [w.id for w in found])
        checkpoint(hook, "after_hold_row")
        for window in found:
            raise_reserved = windows.c.reserved_micros + amount
            connection.execute(update(windows).where(windows.c.id == window.id).values(reserved_micros=raise_reserved))
        checkpoint(hook, "after_window_update")
    return Admission(Outcome.ADMITTED)


def _exists(connection: Connection, reservation_id: str) -> bool:
    return connection.execute(select(holds.c.id).where(holds.c.id == reservation_id)).first() is not None


def _hold(connection: Connection, row: dict[str, object], window_ids: list[int]) -> None:
    connection.execute(insert(holds).values(state=HELD, **row))
    connection.execute(insert(links), [{"reservation_id": row["id"], "window_id": wid} for wid in window_ids])
