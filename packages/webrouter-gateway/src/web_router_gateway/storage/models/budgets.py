"""Budget windows and the reservations held against them; money is integer micro-dollars throughout.

The ``CHECK`` and ``UNIQUE`` constraints back up the ledger's own logic: a window never goes
negative, a hold is always positive, and one window exists per budget and period start.
"""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    Integer,
    String,
    Table,
    UniqueConstraint,
    false,
)

from web_router_gateway.storage.models.base import metadata

# SQLite gives a row id to INTEGER PRIMARY KEY only, so the window id is BIGINT everywhere else.
WindowId = BigInteger().with_variant(Integer(), "sqlite")

HELD = "held"
SETTLED = "settled"
RELEASED = "released"
STATES = (HELD, SETTLED, RELEASED)

budget_windows = Table(
    "budget_windows",
    metadata,
    Column("id", WindowId, primary_key=True, autoincrement=True),
    Column("budget_id", String(128), nullable=False),
    # The period's first instant in the time zone it opened in, as text, so the key is the same on both stores.
    # A key's daily ledger and a team budget hold only its date.
    Column("period_start", String(32), nullable=False),
    # When the period ends, in Unix seconds, fixed when the window opens. NULL when it never does (a lifetime);
    # 0 when the release that opened it did not say, so the window is current until the date passes its period.
    Column("ends_at", BigInteger, nullable=True, server_default="0"),
    # The limit when the window opened: changing a day, week or month budget never rewrites a running window.
    Column("limit_micros", BigInteger, nullable=False),
    Column("hard", Boolean, nullable=False),
    Column("spent_micros", BigInteger, nullable=False, server_default="0"),
    Column("reserved_micros", BigInteger, nullable=False, server_default="0"),
    Column("overage_micros", BigInteger, nullable=False, server_default="0"),
    UniqueConstraint("budget_id", "period_start"),
    CheckConstraint("limit_micros >= 0", name="limit_not_negative"),
    CheckConstraint("spent_micros >= 0", name="spent_not_negative"),
    CheckConstraint("reserved_micros >= 0", name="reserved_not_negative"),
    CheckConstraint("overage_micros >= 0", name="overage_not_negative"),
)

budget_reservations = Table(
    "budget_reservations",
    metadata,
    # The caller's idempotency key: a retry with the same id holds nothing new.
    Column("id", String(128), primary_key=True),
    Column("amount_micros", BigInteger, nullable=False),
    Column("actual_micros", BigInteger, nullable=True),
    Column("state", String(16), nullable=False),
    # Unix seconds; past it (plus a grace period) recovery may charge the hold at its estimate.
    Column("expires_at", BigInteger, nullable=False),
    # Charged at the estimate by recovery, not by a reported cost.
    Column("assumed", Boolean, nullable=False, server_default=false()),
    # The vendor's confirmed cost has replaced the assumed one.
    Column("verified", Boolean, nullable=False, server_default=false()),
    CheckConstraint("amount_micros > 0", name="amount_positive"),
    CheckConstraint("actual_micros >= 0", name="actual_not_negative"),
    CheckConstraint(f"state IN ({', '.join(repr(s) for s in STATES)})", name="known_state"),
    Index("ix_budget_reservations_state_expires_at", "state", "expires_at"),
)

budget_reservation_windows = Table(
    "budget_reservation_windows",
    metadata,
    Column("reservation_id", String(128), ForeignKey("budget_reservations.id"), primary_key=True),
    Column("window_id", WindowId, ForeignKey("budget_windows.id"), primary_key=True),
    Index("ix_budget_reservation_windows_window_id", "window_id"),
)
