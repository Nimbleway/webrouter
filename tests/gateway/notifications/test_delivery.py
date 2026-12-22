"""What a failing destination does: nothing to settlement, a retry when refused, never a second alert."""

from __future__ import annotations

import logging

import httpx
import pytest

from tests.gateway.accounting.admission import reserve
from tests.gateway.accounting.concurrency import contend
from tests.gateway.accounting.db import Db, Store
from tests.gateway.accounting.schema import ensure_window
from tests.gateway.accounting.settlement import settle
from tests.gateway.notifications.helpers import BUDGET, FAR, LIMIT, alert_round, spend, states, webhook
from tests.gateway.notifications.sink import HANG_UP, SECRET, Sink
from web_router_gateway.notifications import destinations


def _half_spent(store: Store) -> int:
    window = ensure_window(store.db, BUDGET, "2026-12-01", LIMIT)
    spend(store.db, window, 5_000_000)
    return window


@pytest.mark.parametrize("status", [503, 404, 302])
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


def test_a_destination_that_is_down_is_retried_and_does_not_hold_up_another(store: Store, sink: Sink) -> None:
    _half_spent(store)
    down = webhook("http://127.0.0.1:1/", "down")  # nothing listens on port 1
    alert_round(store.db, down, webhook(sink.url))
    assert states(store.db) == [(50, "down", "pending"), (50, "ops", "sent")]
    alert_round(store.db, webhook(sink.url, "down"))
    assert sink.percents == [50, 50], "one per destination"


def test_a_refusal_ends_the_round_for_that_destination(store: Store, sink: Sink) -> None:
    spend(store.db, ensure_window(store.db, BUDGET, "2026-12-01", LIMIT), LIMIT)
    sink.status = 503
    alert_round(store.db, webhook(sink.url))
    assert sink.percents == [50]


def test_an_unknown_result_is_never_sent_again(store: Store, sink: Sink, caplog: pytest.LogCaptureFixture) -> None:
    _half_spent(store)
    sink.status = HANG_UP
    alert_round(store.db, webhook(sink.url))
    sink.status = 200
    alert_round(store.db, webhook(sink.url))
    assert len(sink.received) == 1
    assert states(store.db) == [(50, "ops", "sending")]
    assert "to ops may not have arrived" in caplog.text


def test_a_destination_that_never_answers_costs_one_alert(
    store: Store, sink: Sink, monkeypatch: pytest.MonkeyPatch
) -> None:
    spend(store.db, ensure_window(store.db, BUDGET, "2026-12-01", LIMIT), LIMIT)
    monkeypatch.setattr(destinations, "TIMEOUT", httpx.Timeout(0.2))
    sink.answer.clear()
    alert_round(store.db, webhook(sink.url))
    assert not sink.answer.is_set()
    assert [state for _, _, state in states(store.db)] == ["sending", "pending", "pending"], "one alert at risk"


def test_a_stop_leaves_the_remaining_alerts_pending(store: Store, sink: Sink) -> None:
    spend(store.db, ensure_window(store.db, BUDGET, "2026-12-01", LIMIT), LIMIT)
    alert_round(store.db, webhook(sink.url), stopping=sink.arrived.is_set)
    assert [state for _, _, state in states(store.db)] == ["sent", "pending", "pending"]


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
