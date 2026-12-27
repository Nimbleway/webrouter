"""Daily usage totals and the cursor that counts each outbox entry into them once.

Revision ID: 0009
Revises: 0008
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from web_router_gateway.storage.compat import stamp

revision = "0009"
down_revision: str | None = "0008"
branch_labels = None
depends_on = None

SCHEMA_VERSION = 9
MIN_APP_VERSION = "0.1.0.dev0"


def upgrade() -> None:
    cursor = op.create_table(
        "usage_cursor",
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("position", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("name", name=op.f("pk_usage_cursor")),
    )
    op.bulk_insert(cursor, [{"name": "usage_daily", "position": 0}])
    op.create_table(
        "usage_daily",
        sa.Column("team_id", sa.String(length=64), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        *(
            sa.Column(name, sa.String(length=64), nullable=False)
            for name in ("key_id", "provider", "method", "outcome")
        ),
        sa.Column("charges", sa.Integer(), nullable=False),
        sa.Column("spent_micros", sa.BigInteger(), nullable=False),
        sa.Column("assumed_charges", sa.Integer(), nullable=False),
        sa.Column("assumed_micros", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint(
            "team_id", "day", "key_id", "provider", "method", "outcome", name=op.f("pk_usage_daily")
        ),
    )
    stamp(op.get_bind(), SCHEMA_VERSION, MIN_APP_VERSION)


def downgrade() -> None:
    op.drop_table("usage_daily")
    op.drop_table("usage_cursor")
    stamp(op.get_bind(), SCHEMA_VERSION - 1, MIN_APP_VERSION)
