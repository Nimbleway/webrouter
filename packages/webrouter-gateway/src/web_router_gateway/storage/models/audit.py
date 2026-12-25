"""``audit_event``: one row per privileged change or refused attempt (see :mod:`web_router_gateway.audit`)."""

from __future__ import annotations

from sqlalchemy import BigInteger, Column, DateTime, Index, Integer, String, Table, Text

from web_router_gateway.storage.models.base import metadata
from web_router_gateway.storage.models.keys import KID, NAME

CODE = 64

audit_event = Table(
    "audit_event",
    metadata,
    # SQLite numbers rows itself only for a column declared INTEGER.
    Column("id", BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True),
    Column("at", DateTime(timezone=True), nullable=False),
    Column("actor_kind", String(CODE), nullable=False),
    Column("actor_key_id", String(KID), nullable=True),
    Column("actor_name", String(NAME), nullable=True),
    Column("actor_team", String(NAME), nullable=True),  # a member's
    Column("action", String(CODE), nullable=False),
    Column("team", String(NAME), nullable=True),  # the team changed, not the actor's
    Column("target", String(NAME), nullable=True),
    Column("target_key_id", String(KID), nullable=True),  # a virtual key's: its name can pass to another key
    Column("delta", Text, nullable=True),  # JSON
    Column("outcome", String(CODE), nullable=False),  # "done", or the refusal's code
    Index("ix_audit_event_at", "at"),
)
