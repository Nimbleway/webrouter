"""``key_budgets``: the limits an operator sets on one virtual key, at most one per period.

Each row is a budget whose windows live in ``budget_windows`` under :func:`budget_id`. Changing a
row never rewrites a window already open: the new limit applies from the next period. A lifetime budget has
no next period, so its one window takes the new limit at once.
"""

from __future__ import annotations

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Column, DateTime, ForeignKey, String, Table

from web_router_gateway.storage.models.base import metadata
from web_router_gateway.storage.models.keys import KID

key_budgets = Table(
    "key_budgets",
    metadata,
    Column("kid", String(KID), ForeignKey("virtual_key.kid"), primary_key=True),
    Column("period", String(8), primary_key=True),
    Column("limit_micros", BigInteger, nullable=False),
    Column("hard", Boolean, nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    CheckConstraint("limit_micros > 0", name="limit_positive"),
    CheckConstraint("period IN ('day', 'week', 'month', 'lifetime')", name="known_period"),
)


def budget_id(kid: str, period: str) -> str:
    """The ``budget_windows.budget_id`` of a key's budget for ``period``."""
    return f"key:{kid}:{period}"
