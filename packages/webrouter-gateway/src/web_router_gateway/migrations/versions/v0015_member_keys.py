"""Member credentials, and the member who made a virtual key.

Revision ID: 0015
Revises: 0014
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from web_router_gateway.storage.compat import stamp

revision = "0015"
down_revision: str | None = "0014"
branch_labels = None
depends_on = None

SCHEMA_VERSION = 15
MIN_APP_VERSION = "0.1.0.dev0"


def upgrade() -> None:
    op.create_table(
        "member_key",
        sa.Column("kid", sa.String(length=12), nullable=False),
        sa.Column("secret_hash", sa.String(length=64), nullable=False),
        sa.Column("team", sa.String(length=128), nullable=False),
        sa.Column("member", sa.String(length=128), nullable=False),
        sa.Column("max_keys", sa.Integer(), nullable=False),
        sa.Column("period", sa.String(length=8), nullable=False),
        sa.Column("limit_micros", sa.BigInteger(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["team"], ["team.id"], name=op.f("fk_member_key_team_team")),
        sa.PrimaryKeyConstraint("kid", name=op.f("pk_member_key")),
        sa.UniqueConstraint("team", "member", name=op.f("uq_member_key_team")),
    )
    op.add_column("virtual_key", sa.Column("issued_by", sa.String(length=128), nullable=True))
    stamp(op.get_bind(), SCHEMA_VERSION, MIN_APP_VERSION)


def downgrade() -> None:
    # An older schema does not store which keys members made, so those keys are turned off.
    op.execute(
        "UPDATE virtual_key SET disabled_at = CURRENT_TIMESTAMP WHERE issued_by IS NOT NULL AND disabled_at IS NULL"
    )
    # A plain drop, not a batch rebuild: rebuilding virtual_key on SQLite breaks its key_budgets references.
    op.drop_column("virtual_key", "issued_by")
    op.drop_table("member_key")
    stamp(op.get_bind(), SCHEMA_VERSION - 1, MIN_APP_VERSION)
