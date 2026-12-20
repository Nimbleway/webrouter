"""Named virtual keys and their budgets: a key's name is unique in its team, and each key holds one budget per period.

Revision ID: 0006
Revises: 0005
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from web_router_gateway.storage.compat import stamp

revision = "0006"
down_revision: str | None = "0005"
branch_labels = None
depends_on = None

SCHEMA_VERSION = 6
MIN_APP_VERSION = "0.1.0.dev0"


def upgrade() -> None:
    op.create_index("uq_virtual_key_team_alias", "virtual_key", ["team", "alias"], unique=True)
    op.create_table(
        "key_budgets",
        sa.Column("kid", sa.String(length=12), nullable=False),
        sa.Column("period", sa.String(length=8), nullable=False),
        sa.Column("limit_micros", sa.BigInteger(), nullable=False),
        sa.Column("hard", sa.Boolean(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("limit_micros > 0", name=op.f("ck_key_budgets_limit_positive")),
        sa.CheckConstraint("period IN ('day', 'week', 'month')", name=op.f("ck_key_budgets_known_period")),
        sa.ForeignKeyConstraint(["kid"], ["virtual_key.kid"], name=op.f("fk_key_budgets_kid_virtual_key")),
        sa.PrimaryKeyConstraint("kid", "period", name=op.f("pk_key_budgets")),
    )
    stamp(op.get_bind(), SCHEMA_VERSION, MIN_APP_VERSION)


def downgrade() -> None:
    op.drop_table("key_budgets")
    op.drop_index("uq_virtual_key_team_alias", table_name="virtual_key")
    stamp(op.get_bind(), SCHEMA_VERSION - 1, MIN_APP_VERSION)
