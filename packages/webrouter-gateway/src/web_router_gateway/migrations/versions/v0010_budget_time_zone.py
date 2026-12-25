"""Budget periods follow a stored time zone, windows record when they end, and a key can hold a lifetime budget.

Revision ID: 0010
Revises: 0009
"""

from __future__ import annotations

from calendar import monthrange
from datetime import UTC, datetime, timedelta, timezone

import sqlalchemy as sa
from alembic import op

from web_router_gateway.storage.compat import stamp

revision = "0010"
down_revision: str | None = "0009"
branch_labels = None
depends_on = None

SCHEMA_VERSION = 10
MIN_APP_VERSION = "0.1.0.dev0"

KNOWN_PERIOD = "ck_key_budgets_known_period"


def _allow_periods(periods: str) -> None:
    """Rewrite the CHECK on ``key_budgets.period``."""
    known = f"period IN ({periods})"
    if op.get_bind().dialect.name != "sqlite":
        op.drop_constraint(op.f(KNOWN_PERIOD), "key_budgets", type_="check")
        op.create_check_constraint(op.f(KNOWN_PERIOD), "key_budgets", known)
        return
    # SQLite changes a CHECK by copying the table. The copy is spelled out because which checks
    # Alembic finds by itself depends on its release.
    copied = sa.Table(
        "key_budgets",
        sa.MetaData(),
        sa.Column("kid", sa.String(length=12), nullable=False),
        sa.Column("period", sa.String(length=8), nullable=False),
        sa.Column("limit_micros", sa.BigInteger(), nullable=False),
        sa.Column("hard", sa.Boolean(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("limit_micros > 0", name=op.f("ck_key_budgets_limit_positive")),
        sa.CheckConstraint(known, name=op.f(KNOWN_PERIOD)),
        sa.ForeignKeyConstraint(["kid"], ["virtual_key.kid"], name=op.f("fk_key_budgets_kid_virtual_key")),
        sa.PrimaryKeyConstraint("kid", "period", name=op.f("pk_key_budgets")),
    )
    with op.batch_alter_table("key_budgets", copy_from=copied, recreate="always"):
        pass


def _end(budget_id: str, period_start: str) -> int:
    """When a window opened before this revision ends; its budget id ends in its period, or it covers a day.

    The zone was never stored, only its offset at the start, so where the clocks change before the window
    ends this is up to an hour off. A paid call's window stored a bare date: it gets the earliest end any zone
    gives it, since such a window also stays in use until the date changes in the zone in force.
    """
    start = datetime.fromisoformat(period_start)
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone(timedelta(hours=14)))
    days = {"week": 7, "month": monthrange(start.year, start.month)[1]}.get(budget_id.rpartition(":")[2], 1)
    return int((start + timedelta(days=days)).timestamp())


def _fill_in_ends() -> None:
    """Give each window that may still be running its end. The others keep the default, 0: ended."""
    now = datetime.now(UTC)
    windows = sa.table("budget_windows", sa.column("id"), sa.column("budget_id"), sa.column("period_start"))
    # No period is longer than 31 days, and a zone's date is at most a day from the UTC one.
    recent = sa.select(windows).where(windows.c.period_start >= (now - timedelta(days=33)).date().isoformat())
    ends = [{"window": row.id, "end": _end(row.budget_id, row.period_start)} for row in op.get_bind().execute(recent)]
    running = [one for one in ends if one["end"] > now.timestamp()]
    if running:
        op.get_bind().execute(sa.text("UPDATE budget_windows SET ends_at = :end WHERE id = :window"), running)


def upgrade() -> None:
    op.add_column("meta", sa.Column("budget_timezone", sa.String(length=64), nullable=True))
    # Empty means never, as only a lifetime says. The default also covers a window an older Gateway opens later.
    op.add_column("budget_windows", sa.Column("ends_at", sa.BigInteger(), nullable=True, server_default="0"))
    _fill_in_ends()
    _allow_periods("'day', 'week', 'month', 'lifetime'")
    stamp(op.get_bind(), SCHEMA_VERSION, MIN_APP_VERSION)


def downgrade() -> None:
    op.execute("DELETE FROM key_budgets WHERE period = 'lifetime'")
    _allow_periods("'day', 'week', 'month'")
    op.drop_column("budget_windows", "ends_at")
    op.drop_column("meta", "budget_timezone")
    stamp(op.get_bind(), SCHEMA_VERSION - 1, MIN_APP_VERSION)
