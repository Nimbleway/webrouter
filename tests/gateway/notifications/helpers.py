"""Spend against a budget, and one round of alerts, the way the worker runs it."""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from functools import partial

import httpx
from pydantic import SecretStr

from tests.gateway.accounting.admission import reserve
from tests.gateway.accounting.db import Db
from tests.gateway.accounting.settlement import settle
from web_router_gateway.notifications.alerts import deliver, raise_alerts
from web_router_gateway.notifications.destinations import OpenDestination, send

BUDGET = "team:research:month"
LIMIT = 10_000_000
PERCENTS = (50, 80, 100)
FAR = 2**40


def spend(db: Db, window_id: int, micros: int) -> None:
    reservation = str(uuid.uuid4())
    reserve(db, reservation, [window_id], 1, lease_until=FAR)
    assert settle(db, reservation, micros)


def webhook(url: str, name: str = "ops") -> OpenDestination:
    return OpenDestination(name, "webhook", SecretStr(url))


def alert_round(
    db: Db,
    *destinations: OpenDestination,
    since_ms: int = 0,
    opened_since: str | None = None,
    stopping: Callable[[], bool] = lambda: False,
) -> None:
    raise_alerts(db.connection, PERCENTS, [d.id for d in destinations], since_ms, opened_since)
    with httpx.HTTPTransport() as transport:
        for destination in destinations:
            deliver(db.connection, destination, partial(send, transport), stopping)


def states(db: Db) -> list[tuple[int, str, str]]:
    return db.rows("SELECT percent, destination, state FROM budget_alerts ORDER BY destination, percent")


def wait_for(done: Callable[[], object]) -> None:
    deadline = time.monotonic() + 10
    while not done():
        assert time.monotonic() < deadline, "nothing happened in 10 seconds"
        time.sleep(0.01)
