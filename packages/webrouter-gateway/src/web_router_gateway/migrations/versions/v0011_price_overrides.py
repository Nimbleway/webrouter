"""Operator price overrides, and the price version each hold and spend event was priced at.

Holds and events recorded before this revision keep no version.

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
PRICED = ("budget_reservations", "spend_events")


def upgrade() -> None:
    op.create_table(
        "price_overrides",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), autoincrement=True, nullable=False),
        sa.Column("method", sa.String(length=64), nullable=False),
        sa.Column("backend", sa.String(length=64), nullable=False),
        sa.Column("price_usd", sa.String(length=32), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_price_overrides")),
    )
    op.create_index("ix_price_overrides_method_backend_id", "price_overrides", ["method", "backend", "id"])
    for table in PRICED:
        op.add_column(table, sa.Column("price_version", sa.String(length=64), nullable=True))
    stamp(op.get_bind(), SCHEMA_VERSION, MIN_APP_VERSION)


def downgrade() -> None:
    for table in PRICED:
        op.drop_column(table, "price_version")
    op.drop_table("price_overrides")
    stamp(op.get_bind(), SCHEMA_VERSION - 1, MIN_APP_VERSION)
