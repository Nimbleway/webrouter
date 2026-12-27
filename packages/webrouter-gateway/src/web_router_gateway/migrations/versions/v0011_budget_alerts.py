"""Budget alerts: one row per window, percentage, limit and destination, so each is raised once.

Revision ID: 0011
Revises: 0010
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from web_router_gateway.storage.compat import stamp

revision = "0011"
down_revision: str | None = "0010"
branch_labels = None
depends_on = None

SCHEMA_VERSION = 11
MIN_APP_VERSION = "0.1.0.dev0"

_WINDOW_ID = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    op.create_table(
        "budget_alerts",
        sa.Column("window_id", _WINDOW_ID, nullable=False),
        sa.Column("percent", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("limit_micros", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("destination", sa.String(length=63), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("moved_at_ms", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "state IN ('pending', 'sending', 'sent', 'covered')", name=op.f("ck_budget_alerts_known_state")
        ),
        sa.ForeignKeyConstraint(
            ["window_id"], ["budget_windows.id"], name=op.f("fk_budget_alerts_window_id_budget_windows")
        ),
        sa.PrimaryKeyConstraint("window_id", "percent", "limit_micros", "destination", name=op.f("pk_budget_alerts")),
    )
    stamp(op.get_bind(), SCHEMA_VERSION, MIN_APP_VERSION)


def downgrade() -> None:
    op.drop_table("budget_alerts")
    stamp(op.get_bind(), SCHEMA_VERSION - 1, MIN_APP_VERSION)
