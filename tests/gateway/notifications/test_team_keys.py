"""Keys of different teams may share a name; each one's budget alerts on its own, named by its key id."""

from __future__ import annotations

from tests.gateway.accounting.db import Store
from tests.gateway.notifications.helpers import LIMIT, alert_round, spend, webhook
from tests.gateway.notifications.sink import Sink
from web_router_gateway.admin.budgets import set_budget
from web_router_gateway.admin.keys import create_key
from web_router_gateway.admin.teams import create_team
from web_router_gateway.budgets.key_windows import open_windows


def test_keys_of_the_same_name_in_two_teams_each_alert_once(store: Store, sink: Sink) -> None:
    create_team(store.engine, "ml", ())
    kids = [create_key(store.engine, "app", team=team).kid for team in ("default", "ml")]
    for kid in kids:
        set_budget(store.engine, kid, "month", LIMIT)
        with store.engine.connect() as connection:
            spend(store.db, open_windows(connection, kid)[0], LIMIT)
    alert_round(store.db, webhook(sink.url))
    assert sorted(body["budget_id"] for body in sink.received) == sorted(f"key:{kid}:month" for kid in kids)
