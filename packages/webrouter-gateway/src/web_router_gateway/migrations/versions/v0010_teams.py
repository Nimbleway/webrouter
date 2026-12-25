"""Teams and their members.

Every team a key already names gets its row, and so does ``default``, where a key made without a team
goes: each existing key's team exists after the upgrade.

Revision ID: 0010
Revises: 0009
"""

from __future__ import annotations

from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

from web_router_gateway.storage.compat import stamp

revision = "0010"
down_revision: str | None = "0009"
branch_labels = None
depends_on = None

SCHEMA_VERSION = 10
MIN_APP_VERSION = "0.1.0.dev0"
DEFAULT_TEAM = "default"  # frozen here: admin/keys.py may rename its constant, this revision must not change


def upgrade() -> None:
    team = op.create_table(
        "team",
        sa.Column("id", sa.String(length=128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_team")),
    )
    op.create_table(
        "team_member",
        sa.Column("member", sa.String(length=128), nullable=False),
        sa.Column("team", sa.String(length=128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["team"], ["team.id"], name=op.f("fk_team_member_team_team")),
        sa.PrimaryKeyConstraint("team", "member", name=op.f("pk_team_member")),
    )
    keys = sa.table("virtual_key", sa.column("team", sa.String))
    named = set(op.get_bind().execute(sa.select(keys.c.team).distinct()).scalars()) | {DEFAULT_TEAM}
    now = datetime.now(UTC)
    op.bulk_insert(team, [{"id": name, "created_at": now, "deleted_at": None} for name in sorted(named)])
    stamp(op.get_bind(), SCHEMA_VERSION, MIN_APP_VERSION)


def downgrade() -> None:
    op.drop_table("team_member")
    op.drop_table("team")
    stamp(op.get_bind(), SCHEMA_VERSION - 1, MIN_APP_VERSION)
