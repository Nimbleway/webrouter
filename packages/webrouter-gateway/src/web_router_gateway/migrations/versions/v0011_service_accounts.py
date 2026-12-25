"""Service accounts: a team's own holders of keys; a virtual key may belong to one.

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


def upgrade() -> None:
    op.create_table(
        "service_account",
        sa.Column("team", sa.String(length=128), nullable=False),
        sa.Column("name", sa.String(length=63), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["team"], ["team.id"], name=op.f("fk_service_account_team_team")),
        sa.PrimaryKeyConstraint("team", "name", name=op.f("pk_service_account")),
    )
    with op.batch_alter_table("virtual_key") as table:
        table.add_column(sa.Column("service_account", sa.String(length=63), nullable=True))
    stamp(op.get_bind(), SCHEMA_VERSION, MIN_APP_VERSION)


def downgrade() -> None:
    # A plain drop, not a batch rebuild: rebuilding virtual_key on SQLite breaks its key_budgets references.
    op.drop_column("virtual_key", "service_account")
    op.drop_table("service_account")
    stamp(op.get_bind(), SCHEMA_VERSION - 1, MIN_APP_VERSION)
