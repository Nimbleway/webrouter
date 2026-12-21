"""Settle or release a hold exactly once, and keep a working hold's expiry ahead of recovery.

Every path starts with one guarded ``UPDATE ... WHERE state = 'held'``: only the transaction
that changes the state goes on to move money and post the spend event. A repeat finds no row
to change and does nothing, unless recovery charged the hold first: then the late settle or
release corrects that assumed charge once, as :func:`post_verified` does. The windows are then
updated in ascending id order, the order admission locks them in, so settlements over
overlapping windows cannot deadlock.
"""

from __future__ import annotations

from sqlalchemy import Connection, Update, select, update

from web_router_gateway.budgets.events import SpendEvent, SpendKind, SpendSink, discard
from web_router_gateway.budgets.money import charge
from web_router_gateway.budgets.outcomes import Checkpoint, checkpoint
from web_router_gateway.storage.models import budget_reservation_windows as links
from web_router_gateway.storage.models import budget_reservations as holds
from web_router_gateway.storage.models import budget_windows as windows
from web_router_gateway.storage.models.budgets import HELD, RELEASED, SETTLED


def settle(
    connection: Connection, reservation_id: str, actual: int, *, sink: SpendSink = discard, hook: Checkpoint = None
) -> bool:
    """Charge ``actual`` into the windows the hold was taken in; anything above the hold is overage.

    Returns whether this call settled it, or corrected recovery's assumed charge to ``actual``. The
    windows are the ones reserved in, even after a new period has started. ``connection`` must have
    no transaction open.
    """
    actual = charge(actual)
    with connection.begin():
        if not claimed(connection, held(reservation_id).values(state=SETTLED, actual_micros=actual)):
            return _correct(connection, reservation_id, actual, sink)
        checkpoint(hook, "after_state_change")
        amount, window_ids = hold_of(connection, reservation_id)
        move(connection, window_ids, spent=actual, released=amount, overage=max(0, actual - amount))
        checkpoint(hook, "after_window_update")
        sink(connection, SpendEvent(reservation_id, SpendKind.SETTLE, actual, window_ids))
    return True


def release(connection: Connection, reservation_id: str, *, sink: SpendSink = discard) -> bool:
    """Give the hold back unspent: only for work known never to have reached a vendor."""
    with connection.begin():
        if not claimed(connection, held(reservation_id).values(state=RELEASED, actual_micros=0)):
            return _correct(connection, reservation_id, 0, sink)
        amount, window_ids = hold_of(connection, reservation_id)
        move(connection, window_ids, spent=0, released=amount, overage=0)
        sink(connection, SpendEvent(reservation_id, SpendKind.RELEASE, 0, window_ids))
    return True


def post_verified(connection: Connection, reservation_id: str, actual: int, *, sink: SpendSink = discard) -> bool:
    """Replace an assumed charge with the vendor's confirmed one, once, in the hold's original windows.

    The difference may be negative: a confirmed cost below the estimate gives the rest back.
    """
    actual = charge(actual)
    with connection.begin():
        return _correct(connection, reservation_id, actual, sink)


def _correct(connection: Connection, reservation_id: str, actual: int, sink: SpendSink) -> bool:
    """Post ``actual`` over an assumed, unverified charge, inside the caller's transaction."""
    assumed = update(holds).where(
        holds.c.id == reservation_id, holds.c.state == SETTLED, holds.c.assumed.is_(True), holds.c.verified.is_(False)
    )
    if not claimed(connection, assumed.values(verified=True, actual_micros=actual)):
        return False
    amount, window_ids = hold_of(connection, reservation_id)
    move(connection, window_ids, spent=actual - amount, released=0, overage=max(0, actual - amount))
    sink(connection, SpendEvent(reservation_id, SpendKind.VERIFY, actual - amount, window_ids))
    return True


def renew(connection: Connection, reservation_id: str, expires_at: int) -> bool:
    """An owner still working pushes its hold's expiry out, so recovery leaves it alone."""
    with connection.begin():
        return claimed(connection, held(reservation_id).values(expires_at=expires_at))


def held(reservation_id: str) -> Update:
    """An update that touches the reservation only while it is still held."""
    return update(holds).where(holds.c.id == reservation_id, holds.c.state == HELD)


def claimed(connection: Connection, guarded: Update) -> bool:
    changed: int = connection.execute(guarded).rowcount
    return changed == 1


def hold_of(connection: Connection, reservation_id: str) -> tuple[int, tuple[int, ...]]:
    """The held amount and the windows it covers, in ascending id order."""
    amount = connection.execute(select(holds.c.amount_micros).where(holds.c.id == reservation_id)).scalar_one()
    covered = select(links.c.window_id).where(links.c.reservation_id == reservation_id).order_by(links.c.window_id)
    return int(amount), tuple(int(wid) for wid in connection.execute(covered).scalars())


def move(connection: Connection, window_ids: tuple[int, ...], *, spent: int, released: int, overage: int) -> None:
    """Add ``spent`` and ``overage`` to each window and take ``released`` out of its holds.

    ``window_ids`` come from :func:`hold_of` in ascending order, so each update locks its row in that order.
    """
    for window_id in window_ids:
        connection.execute(
            update(windows)
            .where(windows.c.id == window_id)
            .values(
                spent_micros=windows.c.spent_micros + spent,
                reserved_micros=windows.c.reserved_micros - released,
                overage_micros=windows.c.overage_micros + overage,
            )
        )
