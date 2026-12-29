"""The measurement around the strategies: traces, false refusals, lock timing, and the command that writes rows."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from benchmarks.gateway import run
from benchmarks.gateway.measure import Cell, false_refusals, measure
from benchmarks.gateway.stores import Ledger, sqlite_ledger
from benchmarks.gateway.timing import Clock, timed
from benchmarks.gateway.trace import PROFILES, generate
from sqlalchemy import event
from sqlalchemy.exc import OperationalError

from tests.gateway.accounting.admission import reserve
from tests.gateway.accounting.db import sqlite_engine
from tests.gateway.accounting.schema import ensure_window, fresh_store
from tests.gateway.accounting.settlement import settle


def test_a_trace_is_fixed_by_its_seed_and_stops_at_the_first_answer() -> None:
    trace = generate(PROFILES["pessimistic"], 300, 0.01, seed=3)

    assert trace == generate(PROFILES["pessimistic"], 300, 0.01, seed=3)
    assert trace != generate(PROFILES["pessimistic"], 300, 0.01, seed=4)
    assert trace.chain_estimate() == 3 * 500_000
    for call in trace.calls:
        assert [a.provider for a in call.attempts] == ["vendor-a", "vendor-b", "vendor-c"][: len(call.attempts)]
        assert all(a.fate != "ok" for a in call.attempts[:-1])
    assert {a.actual_usd for c in trace.calls for a in c.attempts} == {0.01}


def test_a_refusal_is_false_only_when_what_the_call_owed_still_fits() -> None:
    refused = [(429, 100), (402, 50), (429, 101)]

    assert false_refusals(refused, spent=900, limit=1000) == 2


def test_an_empty_window_reports_no_use_instead_of_dividing_by_zero(ledger: Ledger) -> None:
    row = measure(ledger, Cell("store", "whole_chain", 1, generate(PROFILES["accurate"], 0, 0.0), 0))

    assert (row["calls"], row["limit_usd"], row["utilization"]) == (0, 0.0, 0.0)


@pytest.mark.parametrize("tables_exist", [False, True], ids=["body-fails", "schema-fails"])
def test_a_fresh_store_closes_its_connections_and_engine_whatever_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tables_exist: bool
) -> None:
    path = str(tmp_path / "ledger.sqlite3")
    if tables_exist:
        setup = sqlite_engine(path)
        with setup.begin() as connection:  # a table the migrations create, already there
            connection.exec_driver_sql("CREATE TABLE spend_events (id INTEGER PRIMARY KEY)")
        setup.dispose()
    engine, opened, closed, disposed = sqlite_engine(path), list[Any](), list[Any](), list[bool]()
    event.listen(engine, "connect", lambda dbapi, _: opened.append(dbapi))
    event.listen(engine, "close", lambda dbapi, _: closed.append(dbapi))
    dispose = engine.dispose
    monkeypatch.setattr(engine, "dispose", lambda: disposed.append(True) or dispose())

    with pytest.raises((RuntimeError, OperationalError)), fresh_store("sqlite", engine) as store:
        store.connect()
        raise RuntimeError("the measurement failed")

    assert opened and closed == opened
    assert disposed == [True]


def test_every_hold_and_settle_waits_for_the_write_lock_on_sqlite() -> None:
    clock = Clock()
    with sqlite_ledger() as store:
        db = timed(store.db, clock)
        window = ensure_window(db, "w", "run", 1000)
        reserve(db, "r", [window], 10, lease_until=10**12)
        settle(db, "r", 5)

    assert len(clock.lock_waits) == len(clock.transactions) == 3


@pytest.mark.parametrize("strategy", ["whole_chain", "per_attempt"])
def test_a_row_accounts_for_every_call_under_contention(ledger: Ledger, strategy: str) -> None:
    trace = generate(PROFILES["pessimistic"], 60, 0.002, seed=1)
    limit = trace.owed_micros()

    row = measure(ledger, Cell("store", strategy, 8, trace, limit))

    ends = row["answered"] + row["failed"] + row["refused_429"] + row["refused_402"]
    assert ends == row["calls"] == 60
    assert row["false_refusals"] <= row["refused_429"] + row["refused_402"]
    assert row["utilization"] == pytest.approx(row["spent_usd"] / row["limit_usd"], abs=1e-4)
    assert row["spent_usd"] <= row["limit_usd"]
    assert (row["left_reserved"], row["audit_problems"]) == (0, [])
    assert row["lock_wait_ms"]["p99"] is not None and row["sql_ms"]["p99"] is not None


def test_the_matrix_keeps_its_row_order_and_replays_one_trace_per_profile_and_latency() -> None:
    args = run._args(["--out", "x", "--calls", "3", "--workers", "1,8", "--profiles", "accurate,pessimistic"])

    cells = list(run._cells(args, ["sqlite", "postgres"]))

    assert [(c.trace.name, c.store, c.workers, c.strategy) for c in cells] == [
        (f"{profile}-{ms}ms", store, workers, strategy)
        for profile in ("accurate", "pessimistic")
        for ms in (0, 20)
        for store in ("sqlite", "postgres")
        for workers in (1, 8)
        for strategy in ("whole_chain", "per_attempt")
    ]
    assert len({id(c.trace) for c in cells}) == 4, "every store, worker count and strategy replays the same trace"


def test_the_command_writes_a_row_per_cell_and_both_ten_dollar_windows(tmp_path: Path) -> None:
    args = ["--out", str(tmp_path), "--calls", "12", "--workers", "1,2", "--latency-ms", "0", "--profiles", "accurate"]
    run.main(args)

    rows = [json.loads(line) for line in (tmp_path / "rows.jsonl").read_text(encoding="utf-8").splitlines()]
    stores = {row["store"] for row in rows}
    assert "sqlite" in stores
    assert len(rows) == len(stores) * 2 * 2, "two worker counts, two strategies"
    windows = json.loads((tmp_path / "ten_dollar.json").read_text(encoding="utf-8"))
    assert [(w["store"], w["actual_usd"]) for w in windows] == [
        (s, a) for s in sorted(stores, key=["sqlite", "postgres"].index) for a in (0.01, 0.5)
    ]


@pytest.mark.parametrize("fill", ["0", "-1", "nan", "inf"])
def test_the_command_refuses_a_window_that_is_not_a_positive_multiple(tmp_path: Path, fill: str) -> None:
    with pytest.raises(SystemExit):
        run.main(["--out", str(tmp_path), "--fill", fill])
