"""Drop audit rows past their year."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import Engine, delete, select

from web_router_gateway.storage.models import audit_event

RETENTION = timedelta(days=365)
DELETE_BATCH = 1000


def drop_old(engine: Engine) -> int:
    """Delete up to :data:`DELETE_BATCH` rows older than :data:`RETENTION`; returns how many."""
    row = audit_event.c
    old = select(row.id).where(row.at < datetime.now(UTC) - RETENTION).limit(DELETE_BATCH)
    with engine.begin() as connection:
        return int(connection.execute(delete(audit_event).where(row.id.in_(old))).rowcount)
