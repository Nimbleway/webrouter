"""Request claims: one row per idempotent paid call, so a retry never pays twice.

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
        "request_claim",
        sa.Column("request_id", sa.String(length=32), nullable=False),
        sa.Column("kid", sa.String(length=12), nullable=False),
        sa.Column("team", sa.String(length=128), nullable=False),
        sa.Column("operation", sa.String(length=32), nullable=False),
        sa.Column("key_hash", sa.String(length=64), nullable=False),
        sa.Column("request_hmac", sa.String(length=64), nullable=False),
        sa.Column("hmac_key_id", sa.String(length=16), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_token", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status_code", sa.Integer(), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("retain_until", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("request_id", name=op.f("pk_request_claim")),
        sa.UniqueConstraint("kid", "operation", "key_hash", name=op.f("uq_request_claim_scope")),
    )
    op.create_index(op.f("ix_request_claim_retain_until"), "request_claim", ["retain_until"])
    stamp(op.get_bind(), SCHEMA_VERSION, MIN_APP_VERSION)


def downgrade() -> None:
    op.drop_index(op.f("ix_request_claim_retain_until"), table_name="request_claim")
    op.drop_table("request_claim")
    stamp(op.get_bind(), SCHEMA_VERSION - 1, MIN_APP_VERSION)
