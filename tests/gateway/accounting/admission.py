"""The Gateway's admission, called the way the invariant tests call it: one ``Db``, one outcome."""

from __future__ import annotations

from collections.abc import Sequence

from tests.gateway.accounting.db import Db
from web_router_gateway.budgets import Outcome
from web_router_gateway.budgets import reserve as _reserve
from web_router_gateway.budgets.outcomes import Checkpoint

__all__ = ["Fault", "Outcome", "reserve"]

Fault = Checkpoint
"""Called at named points inside a transaction; raising there simulates a crash."""


def reserve(
    db: Db, reservation_id: str, window_ids: Sequence[int], amount: int, *, lease_until: int, fault: Fault = None
) -> Outcome:
    return _reserve(db.connection, reservation_id, window_ids, amount, expires_at=lease_until, hook=fault).outcome
