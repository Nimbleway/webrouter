"""The event store as the ledger's spend sink, on both stores: what one settlement writes, once, with the money."""

from __future__ import annotations

import threading

import pytest
from sqlalchemy import Connection

from tests.gateway.accounting.audit import audit, window
from tests.gateway.accounting.db import Store
from tests.gateway.accounting.schema import ensure_window
from tests.gateway.events.helpers import CALL, DECISION_ID, attempt_rows, counts, spend_rows
from web_router_gateway import budgets
from web_router_gateway.budgets import SpendEvent, SpendKind
from web_router_gateway.storage.events import AttemptRecord, CallRecord, pending, record, sink_for

NOW = 1_000_000
AT_MS = 1_700_000_000_000


def _held(store: Store, reservation_id: str = "r", amount: int = 10_000, expires_at: int = NOW + 600) -> int:
    team = ensure_window(store.db, "team", "day", 100_000)
    admitted = budgets.reserve(store.db.connection, reservation_id, [team], amount, expires_at=expires_at)
    assert admitted.outcome is budgets.Outcome.ADMITTED
    return team


def test_a_settlement_writes_its_call_attempts_domains_and_one_outbox_row(store: Store) -> None:
    team = _held(store)
    assert budgets.settle(store.db.connection, "r", 9_000, sink=sink_for(CALL, clock=lambda: AT_MS))

    (event,) = spend_rows(store.db)
    assert event["reservation_id"] == "r" and event["kind"] == "settle" and event["amount_micros"] == 9_000
    assert (event["request_id"], event["decision_id"], event["key_id"], event["team_id"]) == (
        "req_01",
        DECISION_ID,
        "key_7",
        "team_3",
    )
    assert (event["selected_backend"], event["answered_position"]) == ("exa", 1)
    assert (event["estimated_micros"], event["total_ms"], event["occurred_at_ms"]) == (8_000, 1_640, AT_MS)
    assert attempt_rows(store.db) == [
        (0, "tavily", None, "failed", "429", 1_200, 5_000),
        (1, "exa", "fast", "answered", None, 400, 3_000),
    ]
    assert sorted(r[0] for r in store.db.rows("SELECT domain FROM access_events")) == ["example.com", "example.org"]
    assert [(e.event_id, e.kind) for e in pending(store.db.connection)] == [(event["id"], "settle")]
    assert window(store.db, team)["spent"] == 9_000
    assert audit(store.db) == []


def test_a_repeated_settlement_writes_nothing(store: Store) -> None:
    _held(store)
    sink = sink_for(CALL)
    assert budgets.settle(store.db.connection, "r", 9_000, sink=sink)
    written = counts(store.db)
    assert not budgets.settle(store.db.connection, "r", 9_000, sink=sink)
    assert not budgets.release(store.db.connection, "r", sink=sink)
    assert (
        counts(store.db) == written == {"spend_events": 1, "attempt_events": 2, "access_events": 2, "event_outbox": 1}
    )


def test_unknown_costs_stay_null(store: Store) -> None:
    _held(store)
    call = CallRecord(method="extract", attempts=(AttemptRecord("jina", "answered"),))
    assert budgets.settle(store.db.connection, "r", 0, sink=sink_for(call))

    (event,) = spend_rows(store.db)
    assert (event["estimated_micros"], event["total_ms"]) == (None, None)
    assert attempt_rows(store.db) == [(0, "jina", None, "answered", None, None, None)]


def test_a_recovered_orphan_is_recorded_as_assumed_with_no_call_context(store: Store) -> None:
    _held(store, expires_at=NOW - 3_600)
    assert budgets.recover_orphans(store.db.connection, NOW, sink=record) == ["r"]

    (event,) = spend_rows(store.db)
    assert (event["kind"], event["amount_micros"], event["assumed"]) == ("settle", 10_000, True)
    assert (event["request_id"], event["decision_id"], event["estimated_micros"]) == (None, None, None)
    assert counts(store.db)["event_outbox"] == 1


def test_a_verified_difference_is_its_own_event_with_its_own_outbox_row(store: Store) -> None:
    _held(store, expires_at=NOW - 3_600)
    budgets.recover_orphans(store.db.connection, NOW, sink=record)
    assert budgets.post_verified(store.db.connection, "r", 7_000, sink=record)

    verify = next(e for e in spend_rows(store.db) if e["kind"] == "verify")
    assert (verify["amount_micros"], verify["assumed"]) == (-3_000, False)
    assert [e.kind for e in pending(store.db.connection)] == ["settle", "verify"]
    assert audit(store.db) == []


def test_every_event_names_the_prices_its_hold_was_made_at_even_without_the_call(store: Store) -> None:
    team = ensure_window(store.db, "team", "day", 100_000)
    connection = store.db.connection
    for name in ("lost", "unsent"):
        budgets.reserve(connection, name, [team], 10_000, expires_at=NOW - 3_600, price_version=f"list-{name}.7")
    budgets.release(connection, "unsent", sink=record)
    budgets.recover_orphans(connection, NOW, sink=record)
    budgets.post_verified(connection, "lost", 7_000, sink=record)
    named = {(e["reservation_id"], e["kind"], e["price_version"]) for e in spend_rows(store.db)}
    lost = {("lost", kind, "list-lost.7") for kind in ("settle", "verify")}
    assert named == {("unsent", "release", "list-unsent.7"), *lost}


def test_a_verify_posting_never_writes_the_calls_attempts(store: Store) -> None:
    _held(store, expires_at=NOW - 3_600)
    budgets.recover_orphans(store.db.connection, NOW, sink=record)
    assert budgets.post_verified(store.db.connection, "r", 7_000, sink=sink_for(CALL))
    assert counts(store.db) == {"spend_events": 2, "attempt_events": 0, "access_events": 0, "event_outbox": 2}
    assumed = {e["kind"]: bool(e["assumed"]) for e in spend_rows(store.db)}
    assert assumed == {"settle": True, "verify": False}


def test_a_release_records_the_call_at_no_cost(store: Store) -> None:
    team = _held(store)
    assert budgets.release(store.db.connection, "r", sink=sink_for(CallRecord(method="search", outcome="refused")))

    (event,) = spend_rows(store.db)
    assert (event["kind"], event["amount_micros"], event["outcome"]) == ("release", 0, "refused")
    assert window(store.db, team) == {"spent": 0, "reserved": 0, "overage": 0}


class WriteFailed(Exception):
    pass


def test_a_write_that_fails_after_its_rows_rolls_the_money_back_with_them(store: Store) -> None:
    team = _held(store)

    def fail_after_writing(connection: Connection, event: SpendEvent) -> None:
        sink_for(CALL)(connection, event)
        raise WriteFailed

    with pytest.raises(WriteFailed):
        budgets.settle(store.db.connection, "r", 9_000, sink=fail_after_writing)

    assert counts(store.db) == dict.fromkeys(("spend_events", "attempt_events", "access_events", "event_outbox"), 0)
    assert window(store.db, team) == {"spent": 0, "reserved": 10_000, "overage": 0}
    assert budgets.settle(store.db.connection, "r", 9_000, sink=sink_for(CALL))
    assert counts(store.db)["event_outbox"] == 1


def test_the_outbox_reads_on_from_a_cursor_in_commit_order(store: Store) -> None:
    team = ensure_window(store.db, "team", "day", 100_000)
    for rid in ("a", "b", "c"):
        budgets.reserve(store.db.connection, rid, [team], 1_000, expires_at=NOW + 600)
    for rid in ("c", "a", "b"):
        budgets.settle(store.db.connection, rid, 500, sink=record)

    first = pending(store.db.connection, limit=2)
    rest = pending(store.db.connection, after=first[-1].position)
    assert [e.reservation_id for e in first + rest] == ["c", "a", "b"]
    assert pending(store.db.connection, after=rest[-1].position) == []


def test_a_later_position_waits_for_an_earlier_one_to_commit(store: Store) -> None:
    """On PostgreSQL a position is taken at insert, so a second writer must wait or an exporter could skip a row."""
    if store.dialect != "postgres":
        pytest.skip("SQLite has one writer, so positions already commit in order")
    team = ensure_window(store.db, "team", "day", 100_000)
    for rid in ("a", "b"):
        budgets.reserve(store.db.connection, rid, [team], 1_000, expires_at=NOW + 600)
    first, second = store.connect(), store.connect()
    open_write = first.connection.begin()
    record(first.connection, SpendEvent("a", SpendKind.RELEASE, 0, (team,)))
    done = threading.Event()

    def later() -> None:
        with second.connection.begin():
            record(second.connection, SpendEvent("b", SpendKind.RELEASE, 0, (team,)))
        done.set()

    worker = threading.Thread(target=later)
    worker.start()
    assert not done.wait(0.5), "the second write committed while an earlier position was still open"
    open_write.commit()
    worker.join(10)
    assert done.is_set()
    assert [e.reservation_id for e in pending(store.db.connection)] == ["a", "b"]
    first.close()
    second.close()
