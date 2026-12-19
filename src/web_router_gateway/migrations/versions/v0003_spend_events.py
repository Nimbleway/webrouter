"""Spend events, their ordered attempts and accessed domains, and the export outbox.

Revision ID: 0003
Revises: 0002
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from web_router_gateway.storage.compat import stamp

revision = "0003"
down_revision: str | None = "0002"
branch_labels = None
depends_on = None

SCHEMA_VERSION = 3
MIN_APP_VERSION = "0.1.0.dev0"

_POSITION = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def _name(length: int = 64) -> sa.String:
    return sa.String(length=length)


def upgrade() -> None:
    _spend_events()
    _attempt_events()
    op.create_table(
        "access_events",
        sa.Column("spend_event_id", _name(36), nullable=False),
        sa.Column("domain", _name(253), nullable=False),
        sa.ForeignKeyConstraint(
            ["spend_event_id"], ["spend_events.id"], name=op.f("fk_access_events_spend_event_id_spend_events")
        ),
        sa.PrimaryKeyConstraint("spend_event_id", "domain", name=op.f("pk_access_events")),
    )
    op.create_table(
        "event_outbox",
        sa.Column("position", _POSITION, autoincrement=True, nullable=False),
        sa.Column("event_id", _name(36), nullable=False),
        sa.Column("created_at_ms", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(["event_id"], ["spend_events.id"], name=op.f("fk_event_outbox_event_id_spend_events")),
        sa.PrimaryKeyConstraint("position", name=op.f("pk_event_outbox")),
        sa.UniqueConstraint("event_id", name=op.f("uq_event_outbox_event_id")),
    )
    stamp(op.get_bind(), SCHEMA_VERSION, MIN_APP_VERSION)


def _spend_events() -> None:
    names = (
        "request_id",
        "decision_id",
        "stage",
        "key_id",
        "team_id",
        "method",
        "router",
        "prefer",
        "selected_backend",
        "selected_mode",
    )
    op.create_table(
        "spend_events",
        sa.Column("id", _name(36), nullable=False),
        sa.Column("reservation_id", _name(128), nullable=False),
        sa.Column("kind", _name(16), nullable=False),
        sa.Column("amount_micros", sa.BigInteger(), nullable=False),
        sa.Column("assumed", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("occurred_at_ms", sa.BigInteger(), nullable=False),
        *(sa.Column(name, _name(), nullable=True) for name in names),
        sa.Column("answered_position", sa.Integer(), nullable=True),
        sa.Column("outcome", _name(), nullable=True),
        sa.Column("cost_source", _name(16), nullable=True),
        sa.Column("estimated_micros", sa.BigInteger(), nullable=True),
        sa.Column("router_ms", sa.BigInteger(), nullable=True),
        sa.Column("router_timeout", sa.Boolean(), nullable=True),
        sa.Column("total_ms", sa.BigInteger(), nullable=True),
        sa.CheckConstraint("kind IN ('settle', 'release', 'verify')", name=op.f("ck_spend_events_known_kind")),
        sa.CheckConstraint("estimated_micros >= 0", name=op.f("ck_spend_events_estimate_not_negative")),
        sa.CheckConstraint("router_ms >= 0 AND total_ms >= 0", name=op.f("ck_spend_events_timing_not_negative")),
        sa.CheckConstraint("answered_position >= 0", name=op.f("ck_spend_events_position_not_negative")),
        sa.ForeignKeyConstraint(
            ["reservation_id"],
            ["budget_reservations.id"],
            name=op.f("fk_spend_events_reservation_id_budget_reservations"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_spend_events")),
        sa.UniqueConstraint("reservation_id", "kind", name=op.f("uq_spend_events_reservation_id")),
    )
    op.create_index("ix_spend_events_occurred_at_ms", "spend_events", ["occurred_at_ms"])


def _attempt_events() -> None:
    op.create_table(
        "attempt_events",
        sa.Column("spend_event_id", _name(36), nullable=False),
        sa.Column("sequence", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("provider", _name(), nullable=False),
        sa.Column("mode", _name(), nullable=True),
        sa.Column("credential_id", _name(), nullable=True),
        sa.Column("outcome", _name(), nullable=False),
        sa.Column("error_class", _name(), nullable=True),
        sa.Column("latency_ms", sa.BigInteger(), nullable=True),
        sa.Column("estimated_micros", sa.BigInteger(), nullable=True),
        sa.Column("reported_micros", sa.BigInteger(), nullable=True),
        sa.Column("cost_source", _name(16), nullable=True),
        sa.CheckConstraint("sequence >= 0", name=op.f("ck_attempt_events_sequence_not_negative")),
        sa.CheckConstraint("latency_ms >= 0", name=op.f("ck_attempt_events_latency_not_negative")),
        sa.CheckConstraint(
            "estimated_micros >= 0 AND reported_micros >= 0", name=op.f("ck_attempt_events_cost_not_negative")
        ),
        sa.ForeignKeyConstraint(
            ["spend_event_id"], ["spend_events.id"], name=op.f("fk_attempt_events_spend_event_id_spend_events")
        ),
        sa.PrimaryKeyConstraint("spend_event_id", "sequence", name=op.f("pk_attempt_events")),
    )


def downgrade() -> None:
    op.drop_table("event_outbox")
    op.drop_table("access_events")
    op.drop_table("attempt_events")
    op.drop_index("ix_spend_events_occurred_at_ms", table_name="spend_events")
    op.drop_table("spend_events")
    stamp(op.get_bind(), SCHEMA_VERSION - 1, MIN_APP_VERSION)
