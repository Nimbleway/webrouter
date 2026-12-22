"""The alert thread: it starts with ``up``, outlives a failed round and stops with the listeners."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine

from tests.gateway.accounting.db import Store, sqlite_engine
from tests.gateway.accounting.schema import ensure_window, fresh_store
from tests.gateway.notifications.helpers import BUDGET, LIMIT, PERCENTS, spend, webhook
from tests.gateway.notifications.sink import Sink
from tests.gateway.server.test_up import running_up
from web_router_gateway.notifications import alert_worker


def _wait_for(done: Callable[[], object]) -> None:
    deadline = time.monotonic() + 10
    while not done():
        assert time.monotonic() < deadline, "nothing happened in 10 seconds"
        time.sleep(0.01)


def _alert_threads() -> list[threading.Thread]:
    return [thread for thread in threading.enumerate() if thread.name == "budget-alerts"]


def test_the_worker_alerts_spend_made_while_it_runs_and_then_stops(store: Store, sink: Sink) -> None:
    window = ensure_window(store.db, BUDGET, "2026-12-01", LIMIT)
    with alert_worker(store.engine, PERCENTS, (webhook(sink.url),), interval=0.01):
        for micros, percents in ((5_000_000, [50]), (3_000_000, [50, 80])):
            spend(store.db, window, micros)
            _wait_for(lambda expected=percents: sink.percents == expected)
    assert _alert_threads() == []


def test_a_start_catches_up_on_old_and_recent_charges(store: Store, sink: Sink) -> None:
    today = datetime.now(UTC).date()
    spend(store.db, ensure_window(store.db, BUDGET, today.isoformat(), LIMIT), 5_000_000)
    ended = (today - timedelta(days=1)).isoformat()
    store.db.execute("UPDATE spend_events SET occurred_at_ms = 0")
    store.db.commit()
    spend(store.db, ensure_window(store.db, BUDGET, ended, LIMIT), 5_000_000)
    store.db.execute("UPDATE spend_events SET occurred_at_ms = occurred_at_ms - 3600000 WHERE occurred_at_ms > 0")
    store.db.commit()
    with alert_worker(store.engine, PERCENTS, (webhook(sink.url),), interval=0.01):
        _wait_for(lambda: len(sink.received) == 2)
    assert {body["period_start"] for body in sink.received} == {today.isoformat(), ended}


def test_a_failed_round_is_logged_and_the_next_one_runs(caplog: pytest.LogCaptureFixture) -> None:
    empty = create_engine("sqlite://")
    with alert_worker(empty, PERCENTS, (webhook("http://127.0.0.1:1/"),), interval=0.01):
        _wait_for(lambda: len(caplog.records) >= 2)
    assert "budget alerts could not be processed (OperationalError)" in caplog.text


def test_no_destination_means_no_thread() -> None:
    with alert_worker(create_engine("sqlite://"), PERCENTS, ()):
        assert _alert_threads() == []


def test_up_sends_alerts_for_committed_spend(tmp_path: Path, sink: Sink) -> None:
    data = tmp_path / "data"
    data.mkdir()
    with fresh_store("sqlite", sqlite_engine(str(data / "gateway.sqlite3"))) as store:
        spend(store.db, ensure_window(store.db, BUDGET, "2026-12-01", LIMIT), 5_000_000)
    config = tmp_path / "gateway.yaml"
    config.write_text("notifications: { destinations: [{ id: ops, kind: webhook, url: env:ALERTS_URL }] }\n")
    with running_up(data, WEB_ROUTER_GATEWAY_CONFIG=str(config), ALERTS_URL=sink.url):
        _wait_for(lambda: sink.percents == [50])
