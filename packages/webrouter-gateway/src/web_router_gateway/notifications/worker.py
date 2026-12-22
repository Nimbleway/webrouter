"""The thread that raises and sends budget alerts beside the listeners.

It reads what settlements committed, in short transactions that end before anything is sent, so a
destination that is down delays alerts, never a call. Each round looks at the windows charged recently.
"""

from __future__ import annotations

import contextlib
import logging
import threading
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from functools import partial

from sqlalchemy import Connection, Engine

from web_router_gateway.notifications.alerts import deliver, raise_alerts
from web_router_gateway.notifications.destinations import OpenDestination, send
from web_router_gateway.providers.outbound import transport_for
from web_router_gateway.storage.events.writer import now_ms

log = logging.getLogger(__name__)

INTERVAL_SECONDS = 60.0
# At startup: every window charged in the last day, and each budget's latest one, however long the Gateway
# was down. A month is the longest period, so an open window started at most this many days ago.
LOOKBACK_MS = 24 * 60 * 60 * 1000
LONGEST_PERIOD_DAYS = 32
# An event is timed before its transaction commits, and replicas' clocks differ a little.
OVERLAP_MS = 5 * 60 * 1000
STOP_SECONDS = 10.0
MSG_ROUND_FAILED = "budget alerts could not be processed (%s); trying again in %.0f seconds"


@contextlib.contextmanager
def alert_worker(
    engine: Engine,
    percents: tuple[int, ...],
    destinations: tuple[OpenDestination, ...],
    *,
    interval: float = INTERVAL_SECONDS,
) -> Iterator[None]:
    """Send alerts from a thread for as long as the block runs; without a destination, do nothing."""
    if not destinations:
        yield
        return
    stop = threading.Event()
    args = (engine, percents, destinations, interval, stop)
    thread = threading.Thread(target=_run, args=args, name="budget-alerts", daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(STOP_SECONDS)


def _run(
    engine: Engine,
    percents: tuple[int, ...],
    destinations: tuple[OpenDestination, ...],
    interval: float,
    stop: threading.Event,
) -> None:
    since = now_ms() - LOOKBACK_MS
    opened_since: str | None = (datetime.now(UTC) - timedelta(days=LONGEST_PERIOD_DAYS)).date().isoformat()
    while not stop.is_set():
        started = now_ms()
        try:
            with engine.connect() as connection:
                raise_alerts(connection, percents, [d.id for d in destinations], since, opened_since)
                since, opened_since = started - OVERLAP_MS, None
                _deliver_all(connection, destinations, stop.is_set)
        except Exception as exc:  # the thread outlives any one round; the text could quote a row or an address
            log.warning(MSG_ROUND_FAILED, type(exc).__name__, interval)
        stop.wait(interval)


def _deliver_all(
    connection: Connection, destinations: tuple[OpenDestination, ...], stopping: Callable[[], bool]
) -> None:
    for destination in destinations:
        with transport_for(destination.url.get_secret_value()) as transport:
            deliver(connection, destination, partial(send, transport), stopping)
