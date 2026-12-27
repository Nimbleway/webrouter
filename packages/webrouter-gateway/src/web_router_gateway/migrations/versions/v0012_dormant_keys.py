"""When each virtual key was last active, and when it was warned about for being unused.

Revision ID: 0012
Revises: 0011
"""

from __future__ import annotations

from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

from web_router_gateway.storage.compat import stamp

revision = "0012"
down_revision: str | None = "0011"
branch_labels = None
depends_on = None

SCHEMA_VERSION = 12
MIN_APP_VERSION = "0.1.0.dev0"


def upgrade() -> None:
    for name in ("last_active_at", "idle_warned_at"):
        op.add_column("virtual_key", sa.Column(name, sa.DateTime(timezone=True), nullable=True))
    # Nobody recorded uses until now, so every key there is starts its unused days today.
    keys = sa.table("virtual_key", sa.column("last_active_at", sa.DateTime(timezone=True)))
    op.get_bind().execute(sa.update(keys).values(last_active_at=datetime.now(UTC)))
    stamp(op.get_bind(), SCHEMA_VERSION, MIN_APP_VERSION)


def downgrade() -> None:
    op.drop_column("virtual_key", "idle_warned_at")
    op.drop_column("virtual_key", "last_active_at")
    stamp(op.get_bind(), SCHEMA_VERSION - 1, MIN_APP_VERSION)
