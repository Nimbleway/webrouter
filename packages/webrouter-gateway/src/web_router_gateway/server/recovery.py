"""Charge the budget holds a crashed call left behind: once as ``up`` starts, then at a fixed interval.

A running call renews its holds, so only a hold whose call is gone, whose end the store could not record, or whose
renewals the store missed or a clock jump overtook, expires;
recovery charges it at its estimate and marks it assumed (see :mod:`web_router_gateway.budgets.recovery`), and a call
still running is corrected to its actual cost when it settles. The passes run in the background, each in a worker
thread, so neither startup nor readiness waits for one. One that fails is logged and the next pass tries again, so a
store that is down never stops ``up``. A pass cannot be cut short once its thread runs: if the store keeps it waiting,
on a lock for instance, a stop waits for that pass to end before ``up`` exits.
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


async def recover_every_interval(engine: Engine) -> None:
    """Run a pass now, then one every :data:`RECOVERY_INTERVAL_SECONDS`, until cancelled."""
    while True:
        await _pass(engine)
        await asyncio.sleep(RECOVERY_INTERVAL_SECONDS)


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
