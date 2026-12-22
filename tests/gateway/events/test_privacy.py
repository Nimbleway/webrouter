"""Prompts, their hashes, URLs, free text and secrets never reach a log, a SQL statement or a row.

Every field of a call and of its attempts is offered marker strings on the way to a settlement. Each
offer is refused, and the call that does settle is the one with only plain values. Every SQL statement
and parameter the engine sends, every log line at DEBUG and every stored row are then searched.
"""

from __future__ import annotations

import hashlib
import logging
from typing import Any

import pytest
from sqlalchemy import event

from tests.gateway.accounting.audit import audit
from tests.gateway.accounting.db import Store
from tests.gateway.accounting.schema import ensure_window
from tests.gateway.events.helpers import CALL, TABLES
from web_router_gateway import budgets
from web_router_gateway.storage.events import AttemptRecord, CallRecord, sink_for

PROMPT = "MARKER-PROMPT best pizza near my flat"
SECRET = "MARKER-SECRET-0000"
URL = "https://MARKER-URL.example.com/private/path?token=MARKER-QUERY"
HASH = hashlib.sha256(PROMPT.encode()).hexdigest()
MARKERS = ("MARKER", HASH, "private/path", "best pizza")

CALL_OFFERS = [
    ("request_id", PROMPT),
    ("decision_id", HASH),
    ("key_id", SECRET + " x"),
    ("team_id", URL),
    ("method", URL),
    ("selected_backend", HASH),
    ("outcome", f"failed: {PROMPT}"),
]
ATTEMPT_OFFERS = [("provider", HASH), ("mode", HASH), ("outcome", PROMPT), ("error_class", f"timeout on {URL}")]


def _leaks(text: str) -> list[str]:
    return [marker for marker in MARKERS if marker in text]


def _stored(store: Store) -> str:
    return "\n".join(repr(store.db.rows(f"SELECT * FROM {table}")) for table in TABLES)


def _refused_offers() -> list[str]:
    """Build every marker-bearing record; return each refusal's text."""
    refusals = []
    for field, value in CALL_OFFERS:
        with pytest.raises(ValueError, match=field) as refused:
            CallRecord(**{field: value})
        refusals.append(str(refused.value))
    for field, value in ATTEMPT_OFFERS:
        with pytest.raises(ValueError, match=field) as refused:
            AttemptRecord(**{"provider": "tavily", "outcome": "failed", field: value})
        refusals.append(str(refused.value))
    with pytest.raises(ValueError, match="domain") as refused:
        CallRecord(domains=(URL,))
    return [*refusals, str(refused.value)]


def test_offered_markers_never_reach_sql_logs_rows_or_refusals(store: Store, caplog: pytest.LogCaptureFixture) -> None:
    sent: list[str] = []

    def capture(_conn: Any, _cursor: Any, statement: str, parameters: Any, _context: Any, _many: bool) -> None:
        sent.append(f"{statement} {parameters!r}")

    team = ensure_window(store.db, "team", "day", 100_000)
    budgets.reserve(store.db.connection, "r", [team], 10_000, expires_at=10**12)
    event.listen(store.engine, "before_cursor_execute", capture)
    try:
        with caplog.at_level(logging.DEBUG):
            refusals = _refused_offers()
            assert budgets.settle(store.db.connection, "r", 9_000, sink=sink_for(CALL))
    finally:
        event.remove(store.engine, "before_cursor_execute", capture)

    assert any("INSERT INTO attempt_events" in statement for statement in sent)
    assert _leaks("\n".join(sent)) == []
    assert _leaks("\n".join(refusals)) == []
    assert _leaks(caplog.text) == []
    assert _leaks(_stored(store)) == []
    assert audit(store.db) == []
