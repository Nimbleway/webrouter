"""Spend against a budget, and one round of alerts, the way the worker runs it."""

from __future__ import annotations

import asyncio
import contextlib
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from datetime import datetime
from functools import partial

import httpx
from pydantic import SecretStr
from sqlalchemy import Engine

from tests.gateway.accounting.admission import reserve
from tests.gateway.accounting.db import Db
from tests.gateway.accounting.settlement import settle
from web_router_gateway.budgets.periods import Period
from web_router_gateway.budgets.windows import use_window
from web_router_gateway.notifications import send_alerts
from web_router_gateway.notifications.alerts import deliver, raise_alerts
from web_router_gateway.notifications.destinations import OpenDestination, send

BUDGET = "team:research:month"
LIMIT = 10_000_000
PERCENTS = (50, 80, 100)
FAR = 2**40


def open_period(db: Db, period: Period, moment: datetime, budget: str = BUDGET) -> int:
    """The window a call at ``moment`` opens, with the end a paid call gives it."""
    with db.connection.begin():
        return use_window(db.connection, budget, period, LIMIT, hard=True, now=moment, zone="UTC")


def spend(db: Db, window_id: int, micros: int) -> None:
    reservation = str(uuid.uuid4())
    reserve(db, reservation, [window_id], 1, lease_until=FAR)
    assert settle(db, reservation, micros)


def change_limit(db: Db, micros: int) -> None:
    """As an admin changes a lifetime limit: its one window stays."""
    db.execute("UPDATE budget_windows SET limit_micros = ?", (micros,))
    db.commit()


def webhook(url: str, name: str = "ops") -> OpenDestination:
    return OpenDestination(name, "webhook", SecretStr(url))


def alert_round(
    db: Db,
    *destinations: OpenDestination,
    stopping: Callable[[], bool] = lambda: False,
) -> None:
    raise_alerts(db.connection.engine, PERCENTS, [d.id for d in destinations])
    with httpx.HTTPTransport() as transport:
        for destination in destinations:
            deliver(db.connection.engine, destination, partial(send, transport), stopping)


@contextlib.contextmanager
def alerting(engine: Engine, *destinations: OpenDestination, interval: float = 0.01) -> Iterator[None]:
    """Run the worker on an event loop of its own while the block runs."""
    stopping = threading.Event()

    async def run() -> None:
        task = asyncio.create_task(send_alerts(engine, PERCENTS, destinations, interval=interval))
        await asyncio.to_thread(stopping.wait)
        task.cancel()  # as `up` stops it: cancelled once, then waited for
        await asyncio.wait([task])

    thread = threading.Thread(target=lambda: asyncio.run(run()))
    thread.start()
    try:
        yield
    finally:
        stopping.set()
        thread.join()


def states(db: Db) -> list[tuple[int, str, str]]:
    return db.rows("SELECT percent, destination, state FROM budget_alerts ORDER BY destination, percent")


def wait_for(done: Callable[[], object]) -> None:
    deadline = time.monotonic() + 10
    while not done():
        assert time.monotonic() < deadline, "nothing happened in 10 seconds"
        time.sleep(0.01)
