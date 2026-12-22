"""Vendor credentials, encrypted, and the check that says which master key opens them.

Revision ID: 0005
Revises: 0004
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from web_router_gateway.storage.compat import stamp

revision = "0005"
down_revision: str | None = "0004"
branch_labels = None
depends_on = None

SCHEMA_VERSION = 5
MIN_APP_VERSION = "0.1.0.dev0"


def upgrade() -> None:
    op.create_table(
        "vendor_credential",
        sa.Column("id", sa.String(length=128), nullable=False),
        sa.Column("wrapped_key", sa.LargeBinary(), nullable=False),
        sa.Column("ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_vendor_credential")),
    )
    op.create_table(
        "master_key_check",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("sealed", sa.LargeBinary(), nullable=False),
        sa.CheckConstraint("id = 1", name=op.f("ck_master_key_check_single_row")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_master_key_check")),
    )
    stamp(op.get_bind(), SCHEMA_VERSION, MIN_APP_VERSION)


def downgrade() -> None:
    op.drop_table("master_key_check")
    op.drop_table("vendor_credential")
    stamp(op.get_bind(), SCHEMA_VERSION - 1, MIN_APP_VERSION)
