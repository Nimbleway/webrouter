"""When an alert is raised: once per percentage, period, limit and destination."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import event

from tests.gateway.accounting.concurrency import contend
from tests.gateway.accounting.db import Db, Store
from tests.gateway.accounting.schema import ensure_window
from tests.gateway.notifications.helpers import (
    BUDGET,
    LIMIT,
    PERCENTS,
    alert_round,
    change_limit,
    open_period,
    spend,
    states,
    webhook,
)
from tests.gateway.notifications.sink import Sink
from web_router_gateway.notifications import alerts


def test_each_percentage_is_alerted_when_spend_reaches_it(store: Store, sink: Sink) -> None:
    window = ensure_window(store.db, BUDGET, "2026-12-01", LIMIT)
    expected = {4_999_999: [], 1: [50], 3_500_000: [50, 80], 2_000_000: [50, 80, 100]}
    for micros, percents in expected.items():
        spend(store.db, window, micros)
        alert_round(store.db, webhook(sink.url))
        assert sink.percents == percents
    assert states(store.db) == [(percent, "ops", "sent") for percent in PERCENTS]


def test_only_the_highest_percentage_of_one_round_is_sent(store: Store, sink: Sink) -> None:
    spend(store.db, ensure_window(store.db, BUDGET, "2026-12-01", LIMIT), LIMIT)
    for _ in range(2):
        alert_round(store.db, webhook(sink.url))
    assert sink.percents == [100]
    assert states(store.db) == [(50, "ops", "covered"), (80, "ops", "covered"), (100, "ops", "sent")]


def test_later_rounds_and_more_spend_never_repeat_an_alert(store: Store, sink: Sink) -> None:
    window = ensure_window(store.db, BUDGET, "2026-12-01", LIMIT)
    for micros, percents in ((4_000_000, []), (2_000_000, [50]), (1_000_000, [50]), (500_000, [50])):
        spend(store.db, window, micros)
        alert_round(store.db, webhook(sink.url))
        assert sink.percents == percents


def test_workers_running_at_once_send_each_alert_once(store: Store, sink: Sink) -> None:
    for number in range(5):
        spend(store.db, ensure_window(store.db, f"team:{number}:month", "2026-12-01", LIMIT), LIMIT)

    def work(db: Db, _: int) -> None:
        alert_round(db, webhook(sink.url))

    contend(store.connect, 4, work)
    ids = [body["id"] for body in sink.received]
    assert len(ids) == 5
    assert len(set(ids)) == 5


def test_a_new_period_alerts_again(store: Store, sink: Sink) -> None:
    for period in ("2026-11-01", "2026-12-01"):
        spend(store.db, ensure_window(store.db, BUDGET, period, LIMIT), 5_000_000)
        alert_round(store.db, webhook(sink.url))
    assert [(body["period_start"], body["percent"]) for body in sink.received] == [
        ("2026-11-01", 50),
        ("2026-12-01", 50),
    ]


def test_a_round_covers_open_periods_and_those_that_ended_in_the_last_day(store: Store, sink: Sink) -> None:
    now = datetime.now(UTC)
    spend(store.db, open_period(store.db, "lifetime", now, "lifetime"), 5_000_000)
    spend(store.db, open_period(store.db, "month", now, "open"), 5_000_000)
    for hours in (23, 25):
        ended = open_period(store.db, "day", now, f"ended {hours} hours ago")
        spend(store.db, ended, 5_000_000)
        end = int(now.timestamp()) - hours * 3600
        store.db.execute("UPDATE budget_windows SET ends_at = ? WHERE id = ?", (end, ended))
        store.db.commit()
    alert_round(store.db, webhook(sink.url))
    assert [body["budget_id"] for body in sink.received] == ["lifetime", "open", "ended 23 hours ago"]


def test_lowering_a_limit_alerts_without_another_charge(store: Store, sink: Sink) -> None:
    spend(store.db, open_period(store.db, "lifetime", datetime.now(UTC)), 4_900_000)
    alert_round(store.db, webhook(sink.url))
    change_limit(store.db, 4_900_000)
    alert_round(store.db, webhook(sink.url))
    assert sink.percents == [100]


def test_a_raised_limit_starts_the_percentages_again(store: Store, sink: Sink) -> None:
    window = open_period(store.db, "lifetime", datetime.now(UTC))
    spend(store.db, window, LIMIT)
    sink.status = 503  # never accepted, so it is still waiting when the limit changes
    alert_round(store.db, webhook(sink.url))
    sink.status = 200
    change_limit(store.db, 2 * LIMIT)
    for micros in (1, 5_999_999, 4_000_000):
        spend(store.db, window, micros)
        for _ in range(2):
            alert_round(store.db, webhook(sink.url))
    for limit in (3 * LIMIT, 2 * LIMIT):
        change_limit(store.db, limit)
        alert_round(store.db, webhook(sink.url))
    alerted = [(body["percent"], body["limit_usd"]) for body in sink.received]
    assert alerted == [(100, 10.0), (50, 20.0), (80, 20.0), (100, 20.0), (50, 30.0)]
    assert len({body["id"] for body in sink.received}) == 5


def test_an_alert_waiting_for_an_earlier_limit_is_held_until_that_limit_is_set_back(store: Store, sink: Sink) -> None:
    window = open_period(store.db, "lifetime", datetime.now(UTC))
    sink.status = 400  # rejected, so both limits have a 100% alert waiting
    for limit in (LIMIT, 2 * LIMIT):
        change_limit(store.db, limit)
        spend(store.db, window, LIMIT)
        alert_round(store.db, webhook(sink.url))
    assert [(body["percent"], body["limit_usd"]) for body in sink.received] == [(100, 10.0), (100, 20.0)]
    change_limit(store.db, LIMIT)
    alert_round(store.db, webhook(sink.url))
    assert sink.received[2] == {**sink.received[0], "spent_usd": 20.0}


def test_alerts_are_inserted_together_and_only_once(store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    """A paid call waits while an alert for its budget is being inserted, so a round must be brief."""
    monkeypatch.setattr(alerts, "ROWS_PER_INSERT", 4)
    for number in range(2):
        spend(store.db, ensure_window(store.db, f"team:{number}:month", "2026-12-01", LIMIT), LIMIT)
    inserts: list[bool] = []

    def record(*args: Any) -> None:
        if args[2].startswith("INSERT INTO budget_alerts"):
            inserts.append(args[5])  # whether the driver sends the rows one by one

    event.listen(store.engine, "before_cursor_execute", record)
    for _ in range(2):
        alerts.raise_alerts(store.engine, PERCENTS, ["ops"])
    assert inserts == [False, False], "six alerts, four to a statement"
    assert len(states(store.db)) == 6


def test_a_window_with_no_limit_is_not_alerted(store: Store, sink: Sink) -> None:
    spend(store.db, ensure_window(store.db, "key:abc", "2026-12-01", 0, hard=False), LIMIT)
    alert_round(store.db, webhook(sink.url))
    assert states(store.db) == []
