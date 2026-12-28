"""Daily usage totals, and how far into the outbox they have been counted.

Reports read these; budget admission never does. The dimensions form the primary key, so one the
event did not record is stored as :data:`UNRECORDED` rather than ``NULL``.
"""

from __future__ import annotations

from sqlalchemy import BigInteger, Column, Date, Integer, String, Table

from web_router_gateway.storage.models.base import metadata
from web_router_gateway.storage.models.events import NAME

UNRECORDED = ""

usage_cursor = Table(
    "usage_cursor",
    metadata,
    # One row per consumer of the outbox, added by the migration that adds the consumer.
    Column("name", String(NAME), primary_key=True),
    # The last outbox position the consumer has applied; 0 before the first.
    Column("position", BigInteger, nullable=False),
)

usage_daily = Table(
    "usage_daily",
    metadata,
    Column("team_id", String(NAME), primary_key=True),
    # The UTC day of the charge; a corrected one keeps the day it was first charged on.
    Column("day", Date, primary_key=True),
    Column("key_id", String(NAME), primary_key=True),
    # The backend that answered; when none did, the one tried. UNRECORDED for several, or a late settlement.
    Column("provider", String(NAME), primary_key=True),
    Column("method", String(NAME), primary_key=True),
    Column("outcome", String(NAME), primary_key=True),
    # One per hold charged, so a call that fell back to another backend adds one for each.
    Column("charges", Integer, nullable=False),
    Column("spent_micros", BigInteger, nullable=False),
    # Those whose real amount is unknown, and the estimates the budget was charged for them.
    Column("assumed_charges", Integer, nullable=False),
    Column("assumed_micros", BigInteger, nullable=False),
)
