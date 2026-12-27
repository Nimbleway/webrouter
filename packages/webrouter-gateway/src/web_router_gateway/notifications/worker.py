"""The background task that raises and sends budget alerts beside the listeners.

It reads what settlements committed, in short transactions that end before anything is sent, so a
destination that is down delays alerts, never a call. Each round runs in a thread of its own. After a stop the
round sends nothing more, and the stop waits for it only as long as :mod:`web_router_gateway.periodic` allows. A
round cut off there leaves at most one alert marked as sending, which is sent again later.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from functools import partial

from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from web_router_gateway.notifications.alerts import deliver, raise_alerts
from web_router_gateway.notifications.destinations import MSG_FAILED, OpenDestination, send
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
    task = asyncio.current_task()
    assert task is not None
    # True from the moment the stop cancels this task, while `every` still waits for the round to end.
    args = (engine, percents, destinations, lambda: task.cancelling() > 0)
    await every(interval, _round, *args, what="send budget alerts", at_start=True, server_job=True)


def _round(
    engine: Engine,
    percents: tuple[int, ...],
    destinations: tuple[OpenDestination, ...],
    stopping: Callable[[], bool],
) -> None:
    try:
        raise_alerts(engine, percents, [destination.id for destination in destinations])
        _deliver_all(engine, destinations, stopping)
    except Exception as exc:  # logged here, by type only: the text could quote a row or an address
        log.warning(MSG_ROUND_FAILED, type(exc).__name__)


def _deliver_all(engine: Engine, destinations: tuple[OpenDestination, ...], stopping: Callable[[], bool]) -> None:
    for destination in destinations:
        try:
            with transport_for(destination.url.get_secret_value()) as transport:
                deliver(engine, destination, partial(send, transport), stopping)
        except SQLAlchemyError:  # the store's failure, not this destination's: _round logs it
            raise
        except Exception as exc:  # the other destinations still get theirs; by type only, as in _round
            log.warning(MSG_FAILED, destination.id, type(exc).__name__)
