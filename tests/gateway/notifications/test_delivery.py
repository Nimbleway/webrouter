"""What a failing destination does: nothing to settlement, and a retry until the alert is accepted."""

from __future__ import annotations

import contextlib
import logging
from datetime import UTC, datetime

import httpx
import pytest

from tests.gateway.accounting.admission import reserve
from tests.gateway.accounting.concurrency import contend
from tests.gateway.accounting.db import Db, Store
from tests.gateway.accounting.schema import ensure_window
from tests.gateway.accounting.settlement import settle
from tests.gateway.notifications.helpers import BUDGET, FAR, LIMIT, alert_round, open_period, spend, states, webhook
from tests.gateway.notifications.sink import HANG_UP, SECRET, Sink
from web_router_gateway.notifications import destinations
from web_router_gateway.notifications.alerts import deliver
from web_router_gateway.notifications.destinations import Delivery

OTHER = "team:sales:month"


def _half_spent(store: Store) -> int:
    window = ensure_window(store.db, BUDGET, "2026-12-01", LIMIT)
    spend(store.db, window, 5_000_000)
    return window


def _two_half_spent(store: Store) -> None:
    for budget in (BUDGET, OTHER):
        spend(store.db, ensure_window(store.db, budget, "2026-12-01", LIMIT), 5_000_000)


@pytest.mark.parametrize("status", [503, HANG_UP])
def test_an_error_answer_is_retried_until_it_is_accepted_once(store: Store, sink: Sink, status: int) -> None:
    _half_spent(store)
    sink.status = status
    alert_round(store.db, webhook(sink.url))
    assert states(store.db) == [(50, "ops", "pending")]
    sink.status = 200
    alert_round(store.db, webhook(sink.url))
    alert_round(store.db, webhook(sink.url))
    assert states(store.db) == [(50, "ops", "sent")]
    assert len(sink.received) == 2, "one refused, one accepted"


def test_a_destination_that_is_down_is_retried_and_does_not_hold_up_another(
    store: Store, sink: Sink, caplog: pytest.LogCaptureFixture
) -> None:
    _half_spent(store)
    down = webhook(f"http://127.0.0.1:1/{SECRET}", "down")  # nothing listens on port 1
    alert_round(store.db, down, webhook(sink.url))
    assert states(store.db) == [(50, "down", "pending"), (50, "ops", "sent")]
    alert_round(store.db, webhook(sink.url, "down"))
    assert sink.percents == [50, 50], "one per destination"
    assert "alerts to down failed" in caplog.text
    assert SECRET not in caplog.text


def test_a_waiting_alert_gives_way_to_a_higher_one(store: Store, sink: Sink) -> None:
    window = _half_spent(store)
    sink.status = 503
    alert_round(store.db, webhook(sink.url))
    spend(store.db, window, 3_000_000)
    sink.status = 200
    alert_round(store.db, webhook(sink.url))
    assert sink.percents == [50, 80]
    assert states(store.db) == [(50, "ops", "covered"), (80, "ops", "sent")]


def test_a_lower_alert_that_comes_back_after_a_higher_one_is_not_sent(store: Store, sink: Sink) -> None:
    window = _half_spent(store)
    alert_round(store.db, webhook(sink.url), stopping=lambda: True)

    def another_replica_sends_the_higher_one(*_: object) -> Delivery:
        with contextlib.closing(store.connect()) as other:
            spend(other, window, 3_000_000)
            alert_round(other, webhook(sink.url))
        return Delivery.UNAVAILABLE

    deliver(store.db.connection.engine, webhook(sink.url), another_replica_sends_the_higher_one, lambda: False)
    alert_round(store.db, webhook(sink.url))
    assert sink.percents == [80]


def test_a_waiting_alert_is_held_back_while_a_raised_limit_makes_it_untrue(store: Store, sink: Sink) -> None:
    window = open_period(store.db, "lifetime", datetime.now(UTC))
    spend(store.db, window, LIMIT)
    sink.status = 503
    alert_round(store.db, webhook(sink.url))
    sink.status = 200
    store.db.execute("UPDATE budget_windows SET limit_micros = ?", (2 * LIMIT,))  # as an admin raises a lifetime limit
    store.db.commit()
    alert_round(store.db, webhook(sink.url))
    assert len(sink.received) == 1
    spend(store.db, window, LIMIT)
    alert_round(store.db, webhook(sink.url))
    assert [(body["percent"], body["limit_usd"]) for body in sink.received] == [(100, 10.0), (100, 20.0)]


@pytest.mark.parametrize("status", [503, 429, 302])
def test_a_destination_that_takes_no_alert_gets_one_request_a_round(store: Store, sink: Sink, status: int) -> None:
    _two_half_spent(store)
    sink.status = status
    alert_round(store.db, webhook(sink.url))
    assert len(sink.received) == 1


def test_a_rejected_alert_does_not_hold_up_another_budget(store: Store, sink: Sink) -> None:
    _half_spent(store)
    spend(store.db, ensure_window(store.db, OTHER, "2026-12-01", LIMIT), LIMIT)
    sink.status_for[BUDGET] = 404
    for _ in range(2):
        alert_round(store.db, webhook(sink.url))
    assert [(body["budget_id"], body["percent"]) for body in sink.received] == [
        (BUDGET, 50),
        (OTHER, 100),
        (BUDGET, 50),
    ]


@pytest.mark.parametrize(("minutes", "sent"), [(4, []), (6, [50])])
def test_an_alert_left_by_a_stopped_process_is_sent_later(
    store: Store, sink: Sink, minutes: int, sent: list[int]
) -> None:
    _half_spent(store)

    def crash(*_: object) -> Delivery:
        raise RuntimeError("the process stopped here")

    alert_round(store.db, webhook(sink.url), stopping=lambda: True)
    with pytest.raises(RuntimeError):
        deliver(store.db.connection.engine, webhook(sink.url), crash, lambda: False)
    store.db.execute(f"UPDATE budget_alerts SET moved_at_ms = moved_at_ms - {minutes * 60_000}")
    store.db.commit()
    alert_round(store.db, webhook(sink.url))
    assert sink.percents == sent


def test_an_alert_answered_too_slowly_is_sent_again_until_it_is_accepted(
    store: Store, sink: Sink, monkeypatch: pytest.MonkeyPatch
) -> None:
    _two_half_spent(store)
    monkeypatch.setattr(destinations, "TIMEOUT", httpx.Timeout(0.2))
    sink.answer.clear()
    alert_round(store.db, webhook(sink.url))
    assert [body["budget_id"] for body in sink.received] == [BUDGET], "one request a round"
    sink.answer.set()
    for _ in range(2):
        alert_round(store.db, webhook(sink.url))
    assert [body["budget_id"] for body in sink.received] == [BUDGET, BUDGET, OTHER]
    assert [state for _, _, state in states(store.db)] == ["sent", "sent"]


def test_settlement_goes_through_while_a_destination_hangs(store: Store, sink: Sink) -> None:
    window = _half_spent(store)
    sink.answer.clear()

    def work(db: Db, number: int) -> bool:
        if number == 0:
            alert_round(db, webhook(sink.url))
            return True
        assert sink.arrived.wait(10)
        reserve(db, "during", [window], 1, lease_until=FAR)
        settled = settle(db, "during", 1_000_000)
        still_waiting = not sink.answer.is_set()
        sink.answer.set()
        return settled and still_waiting

    assert contend(store.connect, 2, work) == [True, True]
    assert states(store.db) == [(50, "ops", "sent")]


@pytest.mark.parametrize("status", [200, 503, HANG_UP])
def test_the_address_is_never_logged(store: Store, sink: Sink, caplog: pytest.LogCaptureFixture, status: int) -> None:
    caplog.set_level(logging.DEBUG)
    _half_spent(store)
    sink.status = status
    alert_round(store.db, webhook(sink.url))
    assert sink.received
    assert SECRET not in caplog.text
