"""Spend, ordered attempts, accessed domains and the export outbox, written in the settling transaction.

Money is integer micro-dollars and times are Unix milliseconds. A cost nobody knows stays ``NULL``:
an attempt's reported charge is never filled in from the call's total. No column holds a prompt,
a URL, a hash of either, a parameter, free text or a secret: identifiers and codes only, and a
registrable domain where a URL was involved.
"""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    Integer,
    String,
    Table,
    UniqueConstraint,
    false,
)

from web_router_gateway.storage.models.base import metadata

EVENT_ID = 36
"""A UUID in its 36-character text form: exporters deduplicate by it."""
NAME = 64
"""Identifiers and codes: request, decision, key and team ids, providers, modes, outcomes."""
DOMAIN = 253
# SQLite numbers rows only for INTEGER PRIMARY KEY, so the outbox position is BIGINT everywhere else.
Position = BigInteger().with_variant(Integer(), "sqlite")

KINDS = ("settle", "release", "verify")

spend_events = Table(
    "spend_events",
    metadata,
    Column("id", String(EVENT_ID), primary_key=True),
    Column("reservation_id", String(128), ForeignKey("budget_reservations.id"), nullable=False),
    Column("kind", String(16), nullable=False),
    # What this event adds to the windows' spend; a negative ``verify`` gives part of an assumed charge back.
    Column("amount_micros", BigInteger, nullable=False),
    Column("assumed", Boolean, nullable=False, server_default=false()),
    Column("occurred_at_ms", BigInteger, nullable=False),
    Column("request_id", String(NAME), nullable=True),
    Column("decision_id", String(NAME), nullable=True),
    Column("stage", String(NAME), nullable=True),
    Column("key_id", String(NAME), nullable=True),
    Column("team_id", String(NAME), nullable=True),
    Column("method", String(NAME), nullable=True),
    Column("router", String(NAME), nullable=True),
    Column("prefer", String(NAME), nullable=True),
    Column("selected_backend", String(NAME), nullable=True),
    Column("selected_mode", String(NAME), nullable=True),
    # Where in the tried order the answer came from, from 0; NULL when nothing answered.
    Column("answered_position", Integer, nullable=True),
    Column("outcome", String(NAME), nullable=True),
    Column("cost_source", String(16), nullable=True),
    Column("estimated_micros", BigInteger, nullable=True),
    Column("router_ms", BigInteger, nullable=True),
    Column("router_timeout", Boolean, nullable=True),
    Column("total_ms", BigInteger, nullable=True),
    # The ledger posts each kind once per hold; this is the same guard at the database level.
    UniqueConstraint("reservation_id", "kind"),
    CheckConstraint(f"kind IN ({', '.join(repr(k) for k in KINDS)})", name="known_kind"),
    CheckConstraint("estimated_micros >= 0", name="estimate_not_negative"),
    CheckConstraint("router_ms >= 0 AND total_ms >= 0", name="timing_not_negative"),
    CheckConstraint("answered_position >= 0", name="position_not_negative"),
    Index("ix_spend_events_occurred_at_ms", "occurred_at_ms"),
)

attempt_events = Table(
    "attempt_events",
    metadata,
    Column("spend_event_id", String(EVENT_ID), ForeignKey("spend_events.id"), primary_key=True),
    # The order the attempts ran in, from 0.
    Column("sequence", Integer, primary_key=True, autoincrement=False),
    Column("provider", String(NAME), nullable=False),
    Column("mode", String(NAME), nullable=True),
    Column("credential_id", String(NAME), nullable=True),
    Column("outcome", String(NAME), nullable=False),
    # A coded error class, never an exception's message.
    Column("error_class", String(NAME), nullable=True),
    Column("latency_ms", BigInteger, nullable=True),
    Column("estimated_micros", BigInteger, nullable=True),
    # What the vendor reported for this attempt alone; NULL when it reported nothing.
    Column("reported_micros", BigInteger, nullable=True),
    Column("cost_source", String(16), nullable=True),
    CheckConstraint("sequence >= 0", name="sequence_not_negative"),
    CheckConstraint("latency_ms >= 0", name="latency_not_negative"),
    CheckConstraint("estimated_micros >= 0 AND reported_micros >= 0", name="cost_not_negative"),
)

access_events = Table(
    "access_events",
    metadata,
    Column("spend_event_id", String(EVENT_ID), ForeignKey("spend_events.id"), primary_key=True),
    # The registrable domain the call reached, never the URL.
    Column("domain", String(DOMAIN), primary_key=True),
)

event_outbox = Table(
    "event_outbox",
    metadata,
    # The delivery order: an exporter keeps its own cursor over it.
    Column("position", Position, primary_key=True, autoincrement=True),
    Column("event_id", String(EVENT_ID), ForeignKey("spend_events.id"), nullable=False),
    Column("created_at_ms", BigInteger, nullable=False),
    UniqueConstraint("event_id"),
)
