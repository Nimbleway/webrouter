"""Read the committed outbox in delivery order, from a cursor an exporter keeps.

Only committed rows are visible, so whatever survived a crash is exactly what an exporter will
see. Positions commit in order (the writer serializes them on PostgreSQL), so a cursor never
passes a row that has yet to commit. Delivery is at least once: an exporter deduplicates by
``event_id``.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import Connection, select

from web_router_gateway.storage.models import event_outbox, spend_events

DEFAULT_BATCH = 100


@dataclass(frozen=True)
class OutboxEntry:
    position: int
    """Pass the last one read as ``after`` to read on."""
    event_id: str
    reservation_id: str
    kind: str


def pending(connection: Connection, after: int = 0, limit: int = DEFAULT_BATCH) -> list[OutboxEntry]:
    """Up to ``limit`` outbox entries past position ``after``, oldest first.

    ``connection`` must have no transaction open; the read runs in one of its own.
    """
    query = (
        select(event_outbox.c.position, event_outbox.c.event_id, spend_events.c.reservation_id, spend_events.c.kind)
        .join(spend_events, spend_events.c.id == event_outbox.c.event_id)
        .where(event_outbox.c.position > after)
        .order_by(event_outbox.c.position)
        .limit(limit)
    )
    with connection.begin():
        return [OutboxEntry(int(p), str(e), str(r), str(k)) for p, e, r, k in connection.execute(query)]
