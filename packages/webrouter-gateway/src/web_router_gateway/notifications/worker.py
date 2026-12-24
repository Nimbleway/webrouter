"""The background task that raises and sends budget alerts beside the listeners.

It reads what settlements committed, in short transactions that end before anything is sent, so a
destination that is down delays alerts, never a call. Each round runs in a worker thread and looks at the
windows charged recently. A stop waits for the request a round is making, and the round sends nothing more.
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
from web_router_gateway.storage.events.writer import now_ms

log = logging.getLogger(__name__)

INTERVAL_SECONDS = 60.0
# At startup: every window charged in the last day, open now, or ended in the last day, however long the
# Gateway was down.
LOOKBACK_MS = 24 * 60 * 60 * 1000
# An event is timed before its transaction commits, and replicas' clocks differ a little.
OVERLAP_MS = 5 * 60 * 1000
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
    rounds = _Rounds(engine, percents, destinations)
    try:
        await every(interval, rounds.run, what="send budget alerts", at_start=True)
    finally:
        rounds.stopping.set()  # a round already in its thread sends nothing more


class _Rounds:
    def __init__(self, engine: Engine, percents: tuple[int, ...], destinations: tuple[OpenDestination, ...]) -> None:
        self.stopping = threading.Event()
        self._engine = engine
        self._percents = percents
        self._destinations = destinations
        self._since = now_ms() - LOOKBACK_MS
        self._starting = True

    def run(self) -> None:
        started = now_ms()
        try:
            with self._engine.connect() as connection:
                ids = [destination.id for destination in self._destinations]
                raise_alerts(connection, self._percents, ids, self._since, unended=self._starting)
                self._since, self._starting = started - OVERLAP_MS, False
                _deliver_all(connection, self._destinations, self.stopping.is_set)
        except Exception as exc:  # logged here, by type only: the text could quote a row or an address
            log.warning(MSG_ROUND_FAILED, type(exc).__name__)


def _deliver_all(
    connection: Connection, destinations: tuple[OpenDestination, ...], stopping: Callable[[], bool]
) -> None:
    for destination in destinations:
        with transport_for(destination.url.get_secret_value()) as transport:
            deliver(connection, destination, partial(send, transport), stopping)
