"""Charge the budget holds a crashed call left behind: once as ``up`` starts, then at a fixed interval.

A running call renews its holds, so only a hold whose call is gone, whose end the store could not record, or whose
renewals the store missed or a clock jump overtook, expires;
recovery charges it at its estimate and marks it assumed (see :mod:`web_router_gateway.budgets.recovery`), and a call
still running is corrected to its actual cost when it settles. The passes run in the background, each in a thread
of its own, so neither startup nor readiness waits for one. One that fails is logged and the next pass tries again, so
a store that is down never stops ``up``. A stop waits a limited time for a pass that is running (see
:mod:`web_router_gateway.periodic`). Each hold is charged in one transaction, so a pass cut off then leaves the rest
held, for the next start or another replica to charge.

Each pass then drops a batch of the audit rows past their year.
"""

from __future__ import annotations

import logging
import time

from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from web_router_gateway.audit.retention import drop_old
from web_router_gateway.budgets import recover_orphans
from web_router_gateway.periodic import every
from web_router_gateway.server.constants import RECOVERY_INTERVAL_SECONDS
from web_router_gateway.storage.events import record

log = logging.getLogger(__name__)


async def recover_every_interval(engine: Engine) -> None:
    """Run a pass now, then one every :data:`RECOVERY_INTERVAL_SECONDS`, until cancelled."""
    what = "recover abandoned budget holds"
    await every(RECOVERY_INTERVAL_SECONDS, _recover, engine, what=what, at_start=True, server_job=True)


def _recover(engine: Engine) -> int:
    """Charge every expired hold; return how many, never ``False``, so a pass that charged none keeps the loop."""
    with engine.connect() as connection:
        recovered = len(recover_orphans(connection, int(time.time()), sink=record))
    if recovered:
        log.warning("charged %d abandoned budget holds at their estimate", recovered)
    try:
        drop_old(engine)
    except SQLAlchemyError as exc:  # the holds are charged already; the next pass tries again
        log.warning("could not drop old audit rows: %s", type(exc).__name__)
    return recovered
