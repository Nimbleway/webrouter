"""Budget windows and the reservations held against them.

Revision ID: 0003
Revises: 0002
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from web_router_gateway.storage.compat import stamp

revision = "0003"
down_revision: str | None = "0002"
branch_labels = None
depends_on = None

SCHEMA_VERSION = 3
MIN_APP_VERSION = "0.1.0.dev0"

_WINDOW_ID = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    op.create_table(
        "budget_windows",
        sa.Column("id", _WINDOW_ID, autoincrement=True, nullable=False),
        sa.Column("budget_id", sa.String(length=128), nullable=False),
        sa.Column("period_start", sa.String(length=32), nullable=False),
        sa.Column("limit_micros", sa.BigInteger(), nullable=False),
        sa.Column("hard", sa.Boolean(), nullable=False),
        sa.Column("spent_micros", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("reserved_micros", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("overage_micros", sa.BigInteger(), server_default="0", nullable=False),
        sa.CheckConstraint("limit_micros >= 0", name=op.f("ck_budget_windows_limit_not_negative")),
        sa.CheckConstraint("spent_micros >= 0", name=op.f("ck_budget_windows_spent_not_negative")),
        sa.CheckConstraint("reserved_micros >= 0", name=op.f("ck_budget_windows_reserved_not_negative")),
        sa.CheckConstraint("overage_micros >= 0", name=op.f("ck_budget_windows_overage_not_negative")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_budget_windows")),
        sa.UniqueConstraint("budget_id", "period_start", name=op.f("uq_budget_windows_budget_id")),
    )
    op.create_table(
        "budget_reservations",
        sa.Column("id", sa.String(length=128), nullable=False),
        sa.Column("amount_micros", sa.BigInteger(), nullable=False),
        sa.Column("actual_micros", sa.BigInteger(), nullable=True),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("expires_at", sa.BigInteger(), nullable=False),
        sa.Column("assumed", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("verified", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.CheckConstraint("amount_micros > 0", name=op.f("ck_budget_reservations_amount_positive")),
        sa.CheckConstraint("actual_micros >= 0", name=op.f("ck_budget_reservations_actual_not_negative")),
        sa.CheckConstraint("state IN ('held', 'settled', 'released')", name=op.f("ck_budget_reservations_known_state")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_budget_reservations")),
    )
    op.create_index("ix_budget_reservations_state_expires_at", "budget_reservations", ["state", "expires_at"])
    op.create_table(
        "budget_reservation_windows",
        sa.Column("reservation_id", sa.String(length=128), nullable=False),
        sa.Column("window_id", _WINDOW_ID, nullable=False),
        sa.ForeignKeyConstraint(
            ["reservation_id"],
            ["budget_reservations.id"],
            name=op.f("fk_budget_reservation_windows_reservation_id_budget_reservations"),
        ),
        sa.ForeignKeyConstraint(
            ["window_id"], ["budget_windows.id"], name=op.f("fk_budget_reservation_windows_window_id_budget_windows")
        ),
        sa.PrimaryKeyConstraint("reservation_id", "window_id", name=op.f("pk_budget_reservation_windows")),
    )
    op.create_index("ix_budget_reservation_windows_window_id", "budget_reservation_windows", ["window_id"])
    stamp(op.get_bind(), SCHEMA_VERSION, MIN_APP_VERSION)


def downgrade() -> None:
    op.drop_table("budget_reservation_windows")
    op.drop_table("budget_reservations")
    op.drop_table("budget_windows")
    stamp(op.get_bind(), SCHEMA_VERSION - 1, MIN_APP_VERSION)
