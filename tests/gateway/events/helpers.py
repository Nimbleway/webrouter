"""A priced call with a failed first attempt, and readers for what the event store wrote."""

from __future__ import annotations

from typing import Any

from tests.gateway.accounting.db import Db
from web_router_gateway.storage.events import AttemptRecord, CallRecord

DECISION_ID = "8f14e45fceea167a5a36dedd4bea2543"
"""A library decision id: a UUID's 32 hex digits."""

CALL = CallRecord(
    request_id="req_01",
    decision_id=DECISION_ID,
    stage="execution",
    key_id="key_7",
    team_id="team_3",
    method="search",
    router="static",
    prefer="cheap",
    selected_backend="exa",
    answered_position=1,
    outcome="answered",
    cost_source="reported",
    estimated_micros=8_000,
    router_ms=3,
    router_timeout=False,
    total_ms=1_640,
    attempts=(
        AttemptRecord(
            "tavily", "failed", credential_id="cred_1", error_class="429", latency_ms=1_200, estimated_micros=5_000
        ),
        AttemptRecord("exa", "answered", mode="fast", latency_ms=400, estimated_micros=3_000, reported_micros=2_500),
    ),
    domains=("example.com", "example.org"),
)

TABLES = ("spend_events", "attempt_events", "access_events", "event_outbox")


def counts(db: Db) -> dict[str, int]:
    return {table: int(db.rows(f"SELECT COUNT(*) FROM {table}")[0][0]) for table in TABLES}


def spend_rows(db: Db) -> list[dict[str, Any]]:
    cursor = db.execute("SELECT * FROM spend_events ORDER BY occurred_at_ms, kind")
    names = [column[0] for column in cursor.cursor.description]
    found = [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]
    db.commit()
    return found


def attempt_rows(db: Db) -> list[tuple[Any, ...]]:
    return db.rows(
        "SELECT sequence, provider, mode, credential_id, outcome, error_class, latency_ms, estimated_micros,"
        " reported_micros FROM attempt_events ORDER BY sequence"
    )
