"""Charge the budget holds a crashed call left behind: once before ``up`` serves, then at a fixed interval.

A running call renews its holds, so only a hold whose call is gone expires; recovery charges it at its estimate and
marks it assumed (see :mod:`web_router_gateway.budgets.recovery`). Each pass runs in a worker thread. One that fails
is logged and the next pass tries again, so a store that is down never stops ``up``.
"""

from __future__ import annotations

import asyncio
import logging
import time

from sqlalchemy import Engine

from web_router_gateway.budgets import recover_orphans
from web_router_gateway.server.constants import RECOVERY_INTERVAL_SECONDS
from web_router_gateway.storage.events import record

log = logging.getLogger(__name__)


async def start_recovery(engine: Engine) -> asyncio.Task[None]:
    """Run one pass now, then return the task that runs one every :data:`RECOVERY_INTERVAL_SECONDS` until cancelled."""
    await _pass(engine)
    return asyncio.create_task(_every_interval(engine))


async def _every_interval(engine: Engine) -> None:
    while True:
        await asyncio.sleep(RECOVERY_INTERVAL_SECONDS)
        await _pass(engine)


async def _pass(engine: Engine) -> None:
    try:
        recovered = await asyncio.to_thread(_recover, engine)
    except Exception:
        log.warning("could not recover abandoned budget holds; trying again later", exc_info=True)
        return
    if recovered:
        log.warning("charged %d abandoned budget holds at their estimate", recovered)


def _recover(engine: Engine) -> int:
    with engine.connect() as connection:
        return len(recover_orphans(connection, int(time.time()), sink=record))
