"""Virtual keys may list the client address ranges they accept calls from.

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
    with op.batch_alter_table("virtual_key") as table:
        table.add_column(sa.Column("allowed_cidrs", sa.Text(), nullable=True))
    stamp(op.get_bind(), SCHEMA_VERSION, MIN_APP_VERSION)


def downgrade() -> None:
    with op.batch_alter_table("virtual_key") as table:
        table.drop_column("allowed_cidrs")
    stamp(op.get_bind(), SCHEMA_VERSION - 1, MIN_APP_VERSION)
