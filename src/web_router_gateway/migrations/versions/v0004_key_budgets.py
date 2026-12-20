"""Named virtual keys and their budgets: a key's name is unique in its team, and each key holds one budget per period.

Revision ID: 0004
Revises: 0003
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from web_router_gateway.storage.compat import stamp
from web_router_gateway.storage.errors import GatewayStoreError

revision = "0004"
down_revision: str | None = "0003"
branch_labels = None
depends_on = None

SCHEMA_VERSION = 4
MIN_APP_VERSION = "0.1.0.dev0"


def _refuse_repeated_names() -> None:
    """Stop the upgrade, naming each team and its repeated names, before the unique index would fail on them."""
    keys = sa.table("virtual_key", sa.column("team"), sa.column("alias"))
    repeated = (
        sa.select(keys.c.team, keys.c.alias)
        .where(keys.c.alias.is_not(None))
        .group_by(keys.c.team, keys.c.alias)
        .having(sa.func.count() > 1)
        .order_by(keys.c.team, keys.c.alias)
    )
    by_team: dict[str, list[str]] = {}
    for team, alias in op.get_bind().execute(repeated):
        by_team.setdefault(team, []).append(alias)
    if by_team:
        listed = "; ".join(f"team {team!r}: " + ", ".join(map(repr, names)) for team, names in by_team.items())
        raise GatewayStoreError(
            f"cannot upgrade: a key's name must be unique in its team, and these names repeat ({listed}). "
            "Give each key, deleted keys included, a distinct name, then run `migrate` again; nothing was changed."
        )


def upgrade() -> None:
    _refuse_repeated_names()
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
