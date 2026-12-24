"""The background task that raises and sends budget alerts beside the listeners.

It reads what settlements committed, in short transactions that end before anything is sent, so a
destination that is down delays alerts, never a call. Each round runs in a worker thread. A stop waits for
the request a round is making, and the round sends nothing more.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from functools import partial

from sqlalchemy import Connection, Engine

from web_router_gateway.notifications.alerts import deliver, raise_alerts
from web_router_gateway.notifications.destinations import OpenDestination, send
from web_router_gateway.periodic import every
from web_router_gateway.providers.outbound import transport_for

log = logging.getLogger(__name__)

INTERVAL_SECONDS = 60.0
MSG_ROUND_FAILED = "budget alerts could not be processed (%s); they are tried again at the next interval"


async def send_alerts(
    engine: Engine,
    percents: tuple[int, ...],
    destinations: tuple[OpenDestination, ...],
    *,
    interval: float = INTERVAL_SECONDS,
) -> None:
    """Run a round now, then one every ``interval`` seconds, until cancelled; without a destination, do nothing."""
    if not destinations:
        return
    stopping = threading.Event()
    args = (engine, percents, destinations, stopping.is_set)
    try:
        await every(interval, _round, *args, what="send budget alerts", at_start=True)
    finally:
        stopping.set()  # a round already in its thread sends nothing more


def _round(
    engine: Engine,
    percents: tuple[int, ...],
    destinations: tuple[OpenDestination, ...],
    stopping: Callable[[], bool],
) -> None:
    try:
        with engine.connect() as connection:
            raise_alerts(connection, percents, [destination.id for destination in destinations])
            _deliver_all(connection, destinations, stopping)
    except Exception as exc:  # logged here, by type only: the text could quote a row or an address
        log.warning(MSG_ROUND_FAILED, type(exc).__name__)


def _deliver_all(
    connection: Connection, destinations: tuple[OpenDestination, ...], stopping: Callable[[], bool]
) -> None:
    for destination in destinations:
        with transport_for(destination.url.get_secret_value()) as transport:
            deliver(connection, destination, partial(send, transport), stopping)
