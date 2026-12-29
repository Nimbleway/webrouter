"""Charge abandoned holds at their estimate, once; :func:`.settle.post_verified` corrects that charge.

Expiry alone cannot prove money unspent, so an expired hold is charged and marked ``assumed``,
never released. The guard is checked again inside each transaction, so a hold renewed in
between keeps its hold, and racing recoverers charge each orphan once.
"""

from __future__ import annotations

from collections.abc import Callable

from sqlalchemy import Connection, select

from web_router_gateway.budgets.events import SpendEvent, SpendKind, SpendSink
from web_router_gateway.budgets.settle import claimed, held, hold_of, move
from web_router_gateway.storage.models import budget_reservations as holds
from web_router_gateway.storage.models.budgets import HELD, SETTLED

ORPHAN_GRACE_SECONDS = 60
"""A hold is an orphan only once its expiry is this far behind."""

StillActive = Callable[[str], bool]
"""Whether durable job ownership or an unresolved submission still covers a reservation."""


def _never_active(_reservation_id: str) -> bool:
    return False


def recover_orphans(
    connection: Connection, now: int, *, sink: SpendSink, still_active: StillActive = _never_active
) -> list[str]:
    """Charge each hold expired over :data:`ORPHAN_GRACE_SECONDS` ago at its estimate; return their ids.

    ``still_active`` skips a hold whose job or submission is still owned: it stays held.
    ``sink`` has no default, but one that records nothing is still accepted: usage then misses the charge.
    """
    cutoff = now - ORPHAN_GRACE_SECONDS
    expired = select(holds.c.id).where(holds.c.state == HELD, holds.c.expires_at < cutoff).order_by(holds.c.id)
    with connection.begin():
        candidates = [str(rid) for rid in connection.execute(expired).scalars()]
    recovered = []
    for reservation_id in candidates:
        if still_active(reservation_id):
            continue
        guarded = held(reservation_id).where(holds.c.expires_at < cutoff)
        charged = guarded.values(state=SETTLED, actual_micros=holds.c.amount_micros, assumed=True)
        with connection.begin():
            if not claimed(connection, charged):
                continue
            amount, window_ids = hold_of(connection, reservation_id)
            move(connection, window_ids, spent=amount, released=amount, overage=0)
            sink(connection, SpendEvent(reservation_id, SpendKind.SETTLE, amount, window_ids, assumed=True))
        recovered.append(reservation_id)
    return recovered
