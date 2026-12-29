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
from web_router_gateway.budgets.settle import claimed, hold_of
from web_router_gateway.budgets.windows import Window, blocking_ids, classify, earliest_expiry, lock_windows
from web_router_gateway.storage.models import budget_reservation_windows as links
from web_router_gateway.storage.models import budget_reservations as holds
from web_router_gateway.storage.models import budget_windows as windows
from web_router_gateway.storage.models.budgets import HELD

MSG_BAD_AMOUNT = "a hold must be a positive number of micro-dollars, not {amount}"
MSG_NOT_GROWN = "hold {id} is no longer held below {amount} micro-dollars, so it cannot grow to it"


def reserve(
    connection: Connection,
    reservation_id: str,
    window_ids: Sequence[int],
    amount: int,
    *,
    expires_at: int,
    now: int | None = None,
    hook: Checkpoint = None,
) -> Admission:
    """Hold ``amount`` in every window, or refuse with 402 or 429 and hold nothing.

    ``reservation_id`` is the caller's idempotency key. A replay holds nothing new and returns
    ``REPLAYED``: the caller returns the original call's result and never dispatches again.
    ``connection`` must have no transaction open; this call commits or rolls back its own.
    """
    if amount <= 0:
        raise ValueError(MSG_BAD_AMOUNT.format(amount=amount))
    try:
        return _admit(connection, reservation_id, window_ids, amount, expires_at, now, hook)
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
    now: int | None,
    hook: Checkpoint,
) -> Admission:
    with connection.begin():
        found = lock_windows(connection, window_ids)
        checkpoint(hook, "after_lock")
        if _exists(connection, reservation_id):
            return Admission(Outcome.REPLAYED)
        refused = _refused(connection, found, amount, now)
        if refused is not None:
            return refused
        _hold(connection, reservation_id, [w.id for w in found], amount, expires_at)
        checkpoint(hook, "after_hold_row")
        _raise_reserved(connection, found, amount)
        checkpoint(hook, "after_window_update")
    return Admission(Outcome.ADMITTED)


def grow(connection: Connection, reservation_id: str, amount: int, *, expires_at: int) -> Admission:
    """Raise a hold still held to ``amount``, room checked for the difference only, or refuse and change nothing.

    The hold keeps its id, so a retry of a crashed call still finds it. ``connection`` must have no transaction open.

    Raises:
        LookupError: the hold is no longer held, or already holds ``amount`` or more.
    """
    still = (holds.c.id == reservation_id) & (holds.c.state == HELD) & (holds.c.amount_micros < amount)
    with connection.begin():  # the hold row, then its windows: the order settle, release and recovery take them in
        held = connection.execute(select(holds.c.amount_micros).where(still).with_for_update()).scalar_one_or_none()
        if held is None:
            raise LookupError(MSG_NOT_GROWN.format(id=reservation_id, amount=amount))
        found = lock_windows(connection, hold_of(connection, reservation_id)[1])
        if classify(found, amount) is Outcome.BUDGET_EXCEEDED:  # its own hold is not spent: the whole amount counts
            return Admission(Outcome.BUDGET_EXCEEDED)
        refused = _refused(connection, found, amount - held, None)
        if refused is not None:
            return refused
        if not claimed(connection, update(holds).where(still).values(amount_micros=amount, expires_at=expires_at)):
            raise LookupError(MSG_NOT_GROWN.format(id=reservation_id, amount=amount))  # rolls the windows back too
        _raise_reserved(connection, found, amount - held)
    return Admission(Outcome.ADMITTED)


def _refused(connection: Connection, found: Sequence[Window], amount: int, now: int | None) -> Admission | None:
    """Why the locked windows cannot take ``amount`` more, or ``None`` when they can."""
    outcome = classify(found, amount)
    if outcome is Outcome.TEMPORARILY_RESERVED:
        expiry = earliest_expiry(connection, blocking_ids(found, amount))
        clock = int(time.time()) if now is None else now  # read after the lock wait
        return Admission(outcome, retry_after(expiry, clock))
    return None if outcome is Outcome.ADMITTED else Admission(outcome)


def _raise_reserved(connection: Connection, found: Sequence[Window], amount: int) -> None:
    for window in found:
        raise_reserved = windows.c.reserved_micros + amount
        connection.execute(update(windows).where(windows.c.id == window.id).values(reserved_micros=raise_reserved))


def _exists(connection: Connection, reservation_id: str) -> bool:
    return connection.execute(select(holds.c.id).where(holds.c.id == reservation_id)).first() is not None


def _hold(connection: Connection, reservation_id: str, window_ids: list[int], amount: int, expires_at: int) -> None:
    connection.execute(insert(holds).values(id=reservation_id, amount_micros=amount, state=HELD, expires_at=expires_at))
    connection.execute(insert(links), [{"reservation_id": reservation_id, "window_id": wid} for wid in window_ids])
