"""The event store's spend sink: one spend event, its attempts and domains, and one outbox row.

The budget ledger calls a sink inside the transaction that moved the money, and only in the one that
changed the hold's state. Everything written here commits with the money or rolls back with it, so a
committed bill always has its events and its outbox row, and a retried settlement writes nothing twice.
Nothing is logged: the rows are the record.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable

from sqlalchemy import Connection, insert, text

from web_router_gateway.budgets import SpendEvent, SpendKind, SpendSink
from web_router_gateway.storage.events.records import AttemptRecord, CallRecord
from web_router_gateway.storage.models import access_events, attempt_events, event_outbox, spend_events

Clock = Callable[[], int]
"""Unix milliseconds."""

ASSUMED = "assumed"
"""The cost source of a hold recovery charged at its estimate."""
VERIFIED = "verified"
"""The cost source of a vendor-confirmed difference."""
OUTBOX_LOCK = 0x5745_4252_4F55_5401
"""The PostgreSQL advisory lock that hands out outbox positions in commit order."""


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


def sink_for(call: CallRecord | None = None, *, clock: Clock = _now_ms) -> SpendSink:
    """A sink that records ``call`` with whatever the ledger posts for it.

    Pass the result to ``settle`` or ``release``. Without ``call`` (orphan recovery, a verified
    difference) the event carries the reservation and the money, and every other column stays ``NULL``.
    """

    def sink(connection: Connection, event: SpendEvent) -> None:
        write(connection, event, call, clock())

    return sink


record: SpendSink = sink_for()
"""The sink for postings with no call context: ``recover_orphans`` and ``post_verified``."""


def write(connection: Connection, event: SpendEvent, call: CallRecord | None, at_ms: int) -> str:
    """Insert the spend event, its attempts and domains, and its outbox row; return the event id."""
    event_id = str(uuid.uuid4())
    connection.execute(insert(spend_events).values(_spend_row(event_id, event, call, at_ms)))
    if call is not None and event.kind is not SpendKind.VERIFY:
        if call.attempts:
            rows = [_attempt_row(event_id, n, attempt) for n, attempt in enumerate(call.attempts)]
            connection.execute(insert(attempt_events), rows)
        if call.domains:
            connection.execute(insert(access_events), [{"spend_event_id": event_id, "domain": d} for d in call.domains])
    _in_commit_order(connection)
    connection.execute(insert(event_outbox).values(event_id=event_id, created_at_ms=at_ms))
    return event_id


def _in_commit_order(connection: Connection) -> None:
    """Hold the outbox until this transaction ends, so a lower position never commits after a higher one.

    PostgreSQL takes a position when the row is inserted, not when it commits: without this, an exporter
    that read past a later position could never see an earlier one that committed after it. The ledger
    calls its sink last, so the lock is held only for the insert and the commit. SQLite has one writer.
    """
    if connection.dialect.name == "postgresql":
        connection.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": OUTBOX_LOCK})


def _spend_row(event_id: str, event: SpendEvent, call: CallRecord | None, at_ms: int) -> dict[str, object]:
    row: dict[str, object] = {
        "id": event_id,
        "reservation_id": event.reservation_id,
        "kind": event.kind.value,
        "amount_micros": event.amount_micros,
        "assumed": event.assumed,
        "occurred_at_ms": at_ms,
        "cost_source": _cost_source(event, call),
    }
    if call is not None:
        context = {k: v for k, v in vars(call).items() if k not in ("attempts", "domains", "cost_source")}
        row.update(context)
    return row


def _cost_source(event: SpendEvent, call: CallRecord | None) -> str | None:
    if event.assumed:
        return ASSUMED
    if event.kind is SpendKind.VERIFY:
        return VERIFIED
    return call.cost_source if call is not None else None


def _attempt_row(event_id: str, sequence: int, attempt: AttemptRecord) -> dict[str, object]:
    return {"spend_event_id": event_id, "sequence": sequence, **vars(attempt)}
