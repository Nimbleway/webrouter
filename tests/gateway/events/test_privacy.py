"""Prompts, their hashes, URLs, parameters, free text and secrets never reach a log, a SQL statement or a row.

A decision record seeded with marker strings in every field the projection must not read goes
through a whole settlement. Every SQL statement and parameter the engine sends, every log line at
DEBUG and every stored row are then searched for the markers.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import replace
from typing import Any

import pytest
from sqlalchemy import event

from tests.gateway.accounting.audit import audit
from tests.gateway.accounting.db import Store
from tests.gateway.accounting.schema import ensure_window
from tests.gateway.events.helpers import TABLES
from web_router import DecisionRecord
from web_router_gateway import budgets
from web_router_gateway.storage.events import CallRecord, project, sink_for

PROMPT = "MARKER-PROMPT best pizza near my flat"
SECRET = "MARKER-SECRET-0000"
URL = "https://MARKER-URL.example.com/private/path?token=MARKER-QUERY"
HASH = hashlib.sha256(PROMPT.encode()).hexdigest()
MARKERS = ("MARKER", HASH, "private/path", "best pizza")

SEEDED = DecisionRecord(
    decision_id="0c5d7e1a2b3f4c6d8e9f0a1b2c3d4e5f",
    router="static",
    prefer="cheap",
    offered=["search:tavily", "search:exa"],
    merged=["search:tavily", "search:exa"],
    ran=1,
    hops=[{"id": "search:tavily", "error": f"timeout while fetching {URL} with {SECRET}"}],
    attempts=[{"id": "search:tavily", "est_cost_usd": 0.005, "seconds": 1.2}, {"id": "search:exa", "seconds": 0.4}],
    reason=f"chose exa for {PROMPT}",
    params={"query": PROMPT, "api_key": SECRET, "include_domains": [URL]},
    params_source="caller",
    params_reason=f"mapped {PROMPT}",
    dropped={"search:brave": f"no key {SECRET}"},
    excluded={"search:you": PROMPT},
    ignored={"order": URL},
    router_ms=2.5,
    prompt_sha256=HASH,
)


def _leaks(text: str) -> list[str]:
    return [marker for marker in MARKERS if marker in text]


def _stored(store: Store) -> str:
    return "\n".join(repr(store.db.rows(f"SELECT * FROM {table}")) for table in TABLES)


def test_a_seeded_decision_leaves_no_marker_in_sql_logs_or_rows(store: Store, caplog: pytest.LogCaptureFixture) -> None:
    sent: list[str] = []

    def capture(_conn: Any, _cursor: Any, statement: str, parameters: Any, _context: Any, _many: bool) -> None:
        sent.append(f"{statement} {parameters!r}")

    team = ensure_window(store.db, "team", "day", 100_000)
    budgets.reserve(store.db.connection, "r", [team], 10_000, expires_at=10**12)
    call = replace(project(SEEDED), request_id="req_1", key_id="key_1", method="search", domains=("example.com",))
    event.listen(store.engine, "before_cursor_execute", capture)
    try:
        with caplog.at_level(logging.DEBUG):
            assert budgets.settle(store.db.connection, "r", 9_000, sink=sink_for(call))
    finally:
        event.remove(store.engine, "before_cursor_execute", capture)

    assert any("INSERT INTO attempt_events" in statement for statement in sent)
    assert _leaks("\n".join(sent)) == []
    assert _leaks(caplog.text) == []
    assert _leaks(_stored(store)) == []
    assert audit(store.db) == []


def test_a_hash_in_a_code_field_never_reaches_a_row(store: Store) -> None:
    hashed = DecisionRecord(
        router=HASH,
        merged=["search:tavily", f"search:{HASH}:{HASH}"],
        ran=1,
        attempts=[{"id": "search:tavily"}, {"id": f"search:{HASH}:{HASH}"}],
    )
    team = ensure_window(store.db, "team", "day", 100_000)
    budgets.reserve(store.db.connection, "r", [team], 10_000, expires_at=10**12)
    assert budgets.settle(store.db.connection, "r", 9_000, sink=sink_for(project(hashed)))
    assert store.db.rows("SELECT provider FROM attempt_events ORDER BY sequence") == [("tavily",), ("unclassified",)]
    assert _leaks(_stored(store)) == []


def test_the_projection_keeps_codes_and_drops_free_text() -> None:
    call = project(SEEDED)
    assert _leaks(repr(call)) == []
    assert [(a.provider, a.outcome, a.error_class) for a in call.attempts] == [
        ("tavily", "failed", "unclassified"),
        ("exa", "answered", None),
    ]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("request_id", PROMPT),
        ("decision_id", HASH),
        ("router", HASH),
        ("selected_backend", HASH),
        ("key_id", SECRET + " x"),
        ("method", URL),
        ("outcome", f"failed: {PROMPT}"),
    ],
)
def test_a_refused_value_is_named_by_field_and_never_shown(field: str, value: str) -> None:
    with pytest.raises(ValueError, match=field) as refused:
        CallRecord(**{field: value})
    assert _leaks(str(refused.value)) == []


def test_a_url_is_refused_where_a_domain_belongs() -> None:
    with pytest.raises(ValueError, match="domain") as refused:
        CallRecord(domains=(URL,))
    assert _leaks(str(refused.value)) == []
