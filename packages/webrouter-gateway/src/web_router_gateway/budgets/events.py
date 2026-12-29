"""The spend each settlement posts, handed to whoever records spend in the same transaction.

The ledger moves money in the budget windows; the spend and export records belong to the
event store. A :data:`SpendSink` is called inside the settling transaction, after the windows
are updated, so the money and its record commit together or not at all. It is called only by
the transaction that changed the reservation's state, so each event is posted once.
"""

from __future__ import annotations

import enum
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import Connection


class SpendKind(enum.Enum):
    SETTLE = "settle"
    """The final charge for a hold, reported or (when recovered) assumed at its estimate."""
    RELEASE = "release"
    """The hold was given back unspent: the work never reached a vendor."""
    VERIFY = "verify"
    """A vendor-confirmed charge replaced an assumed one; the amount is the difference."""


@dataclass(frozen=True)
class SpendEvent:
    reservation_id: str
    kind: SpendKind
    amount_micros: int
    """What this event adds to ``spent``; a negative ``VERIFY`` gives part of an assumed charge back."""
    window_ids: tuple[int, ...]
    assumed: bool = False


SpendSink = Callable[[Connection, SpendEvent], None]


def discard(_connection: Connection, _event: SpendEvent) -> None:
    """The sink for a ledger with no event store attached: the windows alone record the money."""
