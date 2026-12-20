"""Virtual keys and admin keys: one table per plane, holding only each secret's hash.

Revision ID: 0004
Revises: 0003
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from web_router_gateway.storage.compat import stamp

revision = "0004"
down_revision: str | None = "0003"
branch_labels = None
depends_on = None

SCHEMA_VERSION = 4
MIN_APP_VERSION = "0.1.0.dev0"


def _common(table: str) -> list[sa.schema.SchemaItem]:
    return [
        sa.Column("kid", sa.String(length=12), nullable=False),
        sa.Column("secret_hash", sa.String(length=64), nullable=False),
        sa.Column("previous_hash", sa.String(length=64), nullable=True),
        sa.Column("grace_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("kid", name=op.f(f"pk_{table}")),
    ]


def upgrade() -> None:
    op.create_table(
        "virtual_key",
        *_common("virtual_key"),
        sa.Column("team", sa.String(length=128), nullable=False),
        sa.Column("owner", sa.String(length=128), nullable=True),
        sa.Column("alias", sa.String(length=128), nullable=True),
        sa.Column("disabled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "admin_key",
        *_common("admin_key"),
        sa.Column("actor", sa.String(length=128), nullable=False),
        sa.Column("scopes", sa.Text(), server_default="", nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
    )
    stamp(op.get_bind(), SCHEMA_VERSION, MIN_APP_VERSION)


def downgrade() -> None:
    op.drop_table("admin_key")
    op.drop_table("virtual_key")
