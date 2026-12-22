"""Which budget alerts were raised, and how far each got: one row per window, percentage and destination.

A window is one budget in one period, so the primary key is what makes an alert happen once a period.
"""

from __future__ import annotations

from sqlalchemy import CheckConstraint, Column, ForeignKey, Integer, String, Table

from web_router_gateway.storage.models.base import metadata
from web_router_gateway.storage.models.budgets import WindowId

PENDING = "pending"
# Handed to the destination. It stays here when the result is unknown, and is never sent again.
SENDING = "sending"
SENT = "sent"
# Never sent: a higher percentage of the same window was raised before this one went out.
COVERED = "covered"
ALERT_STATES = (PENDING, SENDING, SENT, COVERED)

budget_alerts = Table(
    "budget_alerts",
    metadata,
    Column("window_id", WindowId, ForeignKey("budget_windows.id"), primary_key=True),
    Column("percent", Integer, primary_key=True, autoincrement=False),
    # The destination's id in gateway.yaml, never its address.
    Column("destination", String(63), primary_key=True),
    Column("state", String(16), nullable=False),
    CheckConstraint(f"state IN ({', '.join(repr(s) for s in ALERT_STATES)})", name="known_state"),
)
