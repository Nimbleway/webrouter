"""Which budget alerts were raised, and how far each got: one row per window, percentage, limit and destination.

A window is one budget in one period, so the primary key is what makes an alert happen once a period for each limit.
"""

from __future__ import annotations

from sqlalchemy import BigInteger, CheckConstraint, Column, ForeignKey, Integer, String, Table

from web_router_gateway.storage.models.base import metadata
from web_router_gateway.storage.models.budgets import WindowId

PENDING = "pending"
# Handed to the destination. A row still here minutes later belongs to a process that stopped.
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
    # The limit it was raised for: a lifetime budget keeps its window when its limit changes.
    Column("limit_micros", BigInteger, primary_key=True, autoincrement=False),
    # The destination's id in gateway.yaml, never its address.
    Column("destination", String(63), primary_key=True),
    Column("state", String(16), nullable=False),
    # When delivery last changed the state, in Unix milliseconds; NULL before the first try.
    Column("moved_at_ms", BigInteger, nullable=True),
    CheckConstraint(f"state IN ({', '.join(repr(s) for s in ALERT_STATES)})", name="known_state"),
)
