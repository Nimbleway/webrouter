"""When an alert is raised: once per percentage, destination and period, and only for recent spend."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

from tests.gateway.accounting.admission import reserve
from tests.gateway.accounting.concurrency import contend
from tests.gateway.accounting.db import Db, Store
from tests.gateway.accounting.schema import ensure_window
from tests.gateway.accounting.settlement import release
from tests.gateway.notifications.helpers import (
    BUDGET,
    FAR,
    LIMIT,
    PERCENTS,
    alert_round,
    open_period,
    spend,
    states,
    webhook,
)
from tests.gateway.notifications.sink import Sink
from web_router_gateway.budgets.periods import Period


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


def test_spend_before_the_lookback_is_not_alerted(store: Store, sink: Sink) -> None:
    spend(store.db, ensure_window(store.db, BUDGET, "2026-12-01", LIMIT), LIMIT)
    alert_round(store.db, webhook(sink.url), since_ms=time.time_ns() // 1_000_000 + 60_000)
    assert states(store.db) == []


def test_a_start_checks_every_period_that_is_open_or_just_ended(store: Store, sink: Sink) -> None:
    now = datetime(2026, 12, 20, 12, tzinfo=UTC)
    yesterday, before = now - timedelta(days=1), now - timedelta(days=2)
    periods: tuple[tuple[Period, datetime], ...] = (
        ("lifetime", now),
        ("month", now),
        ("day", yesterday),
        ("day", before),
    )
    for period, moment in periods:
        spend(store.db, open_period(store.db, period, moment, f"key:{period}:{moment.day}"), 5_000_000)
    store.db.execute("UPDATE spend_events SET occurred_at_ms = 0")
    store.db.commit()
    alert_round(store.db, webhook(sink.url), since_ms=int(yesterday.timestamp() * 1000), unended=True)
    assert [body["budget_id"] for body in sink.received] == ["key:lifetime:20", "key:month:20", "key:day:19"]


def test_a_release_is_not_a_charge(store: Store, sink: Sink) -> None:
    window = ensure_window(store.db, BUDGET, "2026-12-01", LIMIT)
    spend(store.db, window, 9_000_000)
    store.db.execute("UPDATE spend_events SET occurred_at_ms = 0")
    store.db.commit()
    reserve(store.db, "free", [window], 1, lease_until=FAR)
    assert release(store.db, "free")
    alert_round(store.db, webhook(sink.url), since_ms=1)
    assert states(store.db) == []


def test_a_window_with_no_limit_is_not_alerted(store: Store, sink: Sink) -> None:
    spend(store.db, ensure_window(store.db, "key:abc", "2026-12-01", 0, hard=False), LIMIT)
    alert_round(store.db, webhook(sink.url))
    assert states(store.db) == []
