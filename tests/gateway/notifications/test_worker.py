"""The alert task: it starts with ``up``, outlives a failed round and stops with the listeners."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine

from tests.gateway.accounting.db import Store, sqlite_engine
from tests.gateway.accounting.schema import ensure_window, fresh_store
from tests.gateway.notifications.helpers import BUDGET, LIMIT, PERCENTS, alerting, open_period, spend, wait_for, webhook
from tests.gateway.notifications.sink import Sink
from tests.gateway.server.test_up import running_up
from web_router_gateway.notifications import send_alerts, worker
from web_router_gateway.notifications.alerts import raise_alerts


def test_the_worker_alerts_spend_made_while_it_runs(store: Store, sink: Sink) -> None:
    window = ensure_window(store.db, BUDGET, "2026-12-01", LIMIT)
    with alerting(store.engine, webhook(sink.url)):
        for micros, percents in ((5_000_000, [50]), (3_000_000, [50, 80])):
            spend(store.db, window, micros)
            wait_for(lambda expected=percents: sink.percents == expected)


def test_a_stop_during_a_send_sends_nothing_more(store: Store, sink: Sink) -> None:
    for budget in (BUDGET, "team:sales:month"):
        spend(store.db, ensure_window(store.db, budget, "2026-12-01", LIMIT), 5_000_000)
    sink.answer.clear()

    async def stop_during_the_first_send() -> None:
        task = asyncio.create_task(send_alerts(store.engine, PERCENTS, (webhook(sink.url),)))
        await asyncio.to_thread(sink.arrived.wait, 10)
        task.cancel()
        await asyncio.wait([task])
        sink.answer.set()

    asyncio.run(stop_during_the_first_send())
    assert len(sink.received) == 1


def test_a_start_catches_up_on_old_and_recent_charges(store: Store, sink: Sink) -> None:
    now = datetime.now(UTC)
    spend(store.db, open_period(store.db, "lifetime", now, "open"), 5_000_000)
    store.db.execute("UPDATE spend_events SET occurred_at_ms = 0")
    store.db.commit()
    spend(store.db, open_period(store.db, "day", now - timedelta(days=3), "ended"), 5_000_000)
    store.db.execute("UPDATE spend_events SET occurred_at_ms = occurred_at_ms - 3600000 WHERE occurred_at_ms > 0")
    store.db.commit()
    with alerting(store.engine, webhook(sink.url)):
        wait_for(lambda: len(sink.received) == 2)
    assert {body["budget_id"] for body in sink.received} == {"open", "ended"}


def test_a_failed_round_is_logged_and_the_next_one_runs(caplog: pytest.LogCaptureFixture) -> None:
    empty = create_engine("sqlite://")
    with alerting(empty, webhook("http://127.0.0.1:1/")):
        wait_for(lambda: len(caplog.records) >= 2)
    assert "budget alerts could not be processed (OperationalError)" in caplog.text


def test_a_failed_first_round_keeps_the_startup_catch_up(
    store: Store, sink: Sink, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    spend(store.db, ensure_window(store.db, BUDGET, datetime.now(UTC).date().isoformat(), LIMIT), 5_000_000)
    store.db.execute("UPDATE spend_events SET occurred_at_ms = occurred_at_ms - 3600000")
    store.db.commit()
    rounds = iter([RuntimeError("the first round fails")])

    def fail_once(*args: Any, **options: Any) -> None:
        for error in rounds:
            raise error
        raise_alerts(*args, **options)

    monkeypatch.setattr(worker, "raise_alerts", fail_once)
    with alerting(store.engine, webhook(sink.url)):
        wait_for(lambda: sink.percents == [50])
    assert "budget alerts could not be processed (RuntimeError)" in caplog.text


def test_without_a_destination_the_worker_ends() -> None:
    asyncio.run(asyncio.wait_for(send_alerts(create_engine("sqlite://"), PERCENTS, ()), timeout=5))


def test_up_sends_alerts_for_committed_spend(tmp_path: Path, sink: Sink) -> None:
    data = tmp_path / "data"
    data.mkdir()
    with fresh_store("sqlite", sqlite_engine(str(data / "gateway.sqlite3"))) as store:
        spend(store.db, ensure_window(store.db, BUDGET, "2026-12-01", LIMIT), 5_000_000)
    config = tmp_path / "gateway.yaml"
    config.write_text("notifications: { destinations: [{ id: ops, kind: webhook, url: env:ALERTS_URL }] }\n")
    with running_up(data, WEB_ROUTER_GATEWAY_CONFIG=str(config), ALERTS_URL=sink.url):
        wait_for(lambda: sink.percents == [50])
