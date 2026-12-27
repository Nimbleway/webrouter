"""A key's budget that was removed: its window stays, with its limit, but alerts nothing until it is set again."""

from __future__ import annotations

from tests.gateway.accounting.db import Store
from tests.gateway.notifications.helpers import LIMIT, PERCENTS, alert_round, spend, webhook
from tests.gateway.notifications.sink import Sink
from web_router_gateway.admin.budgets import set_budget
from web_router_gateway.admin.keys import create_key
from web_router_gateway.budgets.key_windows import open_windows
from web_router_gateway.notifications.alerts import deliver, raise_alerts
from web_router_gateway.notifications.destinations import Alert, Delivery


def _budgeted_key(store: Store, name: str = "app") -> tuple[str, int]:
    """A key with a monthly budget, and the window its first call opened."""
    kid = create_key(store.engine, name).kid
    set_budget(store.engine, kid, "month", LIMIT)
    with store.engine.connect() as connection:
        return kid, open_windows(connection, kid)[0]


def test_an_alert_waiting_when_its_budget_is_removed_is_held_until_it_is_set_again(store: Store, sink: Sink) -> None:
    kid, window = _budgeted_key(store)
    spend(store.db, window, LIMIT)
    sink.status = 503
    alert_round(store.db, webhook(sink.url))
    sink.status = 200
    for limit, requests in ((None, 1), (LIMIT, 2)):
        set_budget(store.engine, kid, "month", limit)
        alert_round(store.db, webhook(sink.url))
        assert len(sink.received) == requests


def test_a_charge_settled_after_a_budget_was_removed_alerts_only_for_the_keys_other_budget(
    store: Store, sink: Sink
) -> None:
    kid, month = _budgeted_key(store)
    set_budget(store.engine, kid, "lifetime", LIMIT)
    with store.engine.connect() as connection:
        windows = open_windows(connection, kid)
    set_budget(store.engine, kid, "month", None)
    for window in windows:
        spend(store.db, window, LIMIT)
    alert_round(store.db, webhook(sink.url))
    assert len(windows) == 2 and month in windows
    assert [body["budget_id"] for body in sink.received] == [f"key:{kid}:lifetime"]


def test_a_budget_removed_during_a_round_sends_nothing_more(store: Store, sink: Sink) -> None:
    keys = [_budgeted_key(store, name) for name in ("first", "second")]
    for _, window in keys:
        spend(store.db, window, LIMIT)
    raise_alerts(store.engine, PERCENTS, ["ops"])
    sent: list[int] = []

    def send(_: object, alert: Alert) -> Delivery:
        sent.append(alert.window_id)
        set_budget(store.engine, keys[1][0], "month", None)
        return Delivery.SENT

    deliver(store.engine, webhook(sink.url), send, lambda: False)
    assert sent == [keys[0][1]]
