"""The alert task: it starts with ``up``, outlives a failed round and stops with the listeners."""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.exc import OperationalError

from tests.gateway.accounting.db import Store, sqlite_engine
from tests.gateway.accounting.schema import ensure_window, fresh_store
from tests.gateway.notifications.helpers import BUDGET, LIMIT, PERCENTS, alerting, spend, states, wait_for, webhook
from tests.gateway.notifications.sink import DRIP, SECRET, Sink
from tests.gateway.server.test_up import running_up
from web_router_gateway import periodic
from web_router_gateway.notifications import destinations, send_alerts, worker
from web_router_gateway.notifications.destinations import Alert, Delivery, OpenDestination


def test_the_worker_alerts_spend_made_while_it_runs(store: Store, sink: Sink) -> None:
    window = ensure_window(store.db, BUDGET, "2026-12-01", LIMIT)
    with alerting(store.engine, webhook(sink.url), webhook(sink.url, "second")):
        for micros, percents in ((5_000_000, [50] * 2), (3_000_000, [50, 50, 80, 80])):
            spend(store.db, window, micros)
            wait_for(lambda expected=percents: sink.percents == expected)


def test_no_database_connection_is_held_during_a_send(store: Store, sink: Sink) -> None:
    spend(store.db, ensure_window(store.db, BUDGET, "2026-12-01", LIMIT), 5_000_000)
    held: list[int] = []
    event.listen(store.engine, "checkout", lambda *_: held.append(1))
    event.listen(store.engine, "checkin", lambda *_: held.append(-1))
    sink.answer.clear()
    with alerting(store.engine, webhook(sink.url)):
        assert sink.arrived.wait(10)
        assert sum(held) == 0
        sink.answer.set()


def test_a_stop_during_a_send_sends_nothing_more(store: Store, sink: Sink) -> None:
    for budget in (BUDGET, "team:sales:month"):
        spend(store.db, ensure_window(store.db, budget, "2026-12-01", LIMIT), 5_000_000)
    sink.answer.clear()

    async def stop_during_the_first_send() -> None:
        task = asyncio.create_task(send_alerts(store.engine, PERCENTS, (webhook(sink.url),)))
        await asyncio.to_thread(sink.arrived.wait, 10)
        task.cancel()
        sink.answer.set()
        await asyncio.wait([task])

    asyncio.run(stop_during_the_first_send())
    assert len(sink.received) == 1
    assert sorted(state for *_, state in states(store.db)) == ["pending", "sent"]
    assert periodic.STOP_SECONDS > destinations.DEADLINE_SECONDS


def test_a_stop_ends_a_request_whose_answer_drips_in(store: Store, sink: Sink, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(destinations, "DEADLINE_SECONDS", 0.5)
    spend(store.db, ensure_window(store.db, BUDGET, "2026-12-01", LIMIT), 5_000_000)
    sink.status = DRIP
    with alerting(store.engine, webhook(sink.url), interval=60):
        assert sink.arrived.wait(10)
    assert states(store.db) == [(50, "ops", "pending")], "the stop waited for the round, and no longer"
    assert sink.hung_up.wait(5), "the request itself ended"


def test_a_failed_round_is_logged_and_the_next_one_runs(caplog: pytest.LogCaptureFixture) -> None:
    empty = create_engine("sqlite://")
    with alerting(empty, webhook("http://127.0.0.1:1/")):
        wait_for(lambda: len(caplog.records) >= 2)
    assert "budget alerts could not be processed (OperationalError)" in caplog.text


def test_an_unexpected_error_in_one_destination_leaves_the_next_its_alerts(
    store: Store, sink: Sink, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def failing(transport: httpx.BaseTransport, destination: OpenDestination, alert: Alert) -> Delivery:
        if destination.id == "broken":
            raise RuntimeError(sink.url)
        return destinations.send(transport, destination, alert)

    monkeypatch.setattr(worker, "send", failing)
    spend(store.db, ensure_window(store.db, BUDGET, "2026-12-01", LIMIT), 5_000_000)
    with alerting(store.engine, webhook(sink.url, "broken"), webhook(sink.url), interval=60):
        assert sink.arrived.wait(10)
    assert "budget alerts to broken failed (RuntimeError)" in caplog.text
    assert SECRET not in caplog.text


def test_a_store_that_fails_during_delivery_is_not_logged_as_a_failing_destination(
    store: Store, sink: Sink, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def store_down(*_: object) -> None:
        raise OperationalError("SELECT", {}, Exception("store down"))

    monkeypatch.setattr(worker, "deliver", store_down)
    with alerting(store.engine, webhook(sink.url)):
        wait_for(lambda: "budget alerts could not be processed (OperationalError)" in caplog.text)
    assert "budget alerts to" not in caplog.text


def test_without_a_destination_the_worker_ends() -> None:
    asyncio.run(asyncio.wait_for(send_alerts(create_engine("sqlite://"), PERCENTS, ()), timeout=5))


def test_up_sends_alerts_for_committed_spend(tmp_path: Path, sink: Sink) -> None:
    data = tmp_path / "data"
    data.mkdir()
    with fresh_store("sqlite", sqlite_engine(str(data / "gateway.sqlite3"))) as store:
        spend(store.db, ensure_window(store.db, BUDGET, "2026-12-01", LIMIT), 5_000_000)
    config = tmp_path / "gateway.yaml"
    config.write_text(
        "notifications: { percents: [40], destinations: [{ id: ops, kind: webhook, url: env:ALERTS_URL }] }\n"
    )
    with running_up(data, WEB_ROUTER_GATEWAY_CONFIG=str(config), ALERTS_URL=sink.url):
        wait_for(lambda: sink.percents == [40])
