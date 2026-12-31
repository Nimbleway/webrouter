"""The background task that keeps the daily totals up to date while ``up`` runs.

Each pass counts one batch in one transaction, so a pass cut off partway leaves the totals and the cursor as they
were, and several Gateways on one database take turns. One batch a pass keeps the pass short, however much is waiting:
SQLite's other writers wait for it, and so does a stop.
"""

from __future__ import annotations

from sqlalchemy import Engine

from web_router_gateway.periodic import every
from web_router_gateway.usage.rollup import roll_up

INTERVAL_SECONDS = 10.0
BATCH = 5000
"""Far above :data:`~web_router_gateway.usage.rollup.DEFAULT_BATCH`, so a pass every interval keeps up with
nearly 500 outbox entries a second."""


async def count_usage(engine: Engine) -> None:
    """Count a batch now, then one every :data:`INTERVAL_SECONDS`, until cancelled."""
    what = "count usage into the daily totals"
    await every(INTERVAL_SECONDS, _count, engine, what=what, at_start=True, server_job=True)


def _count(engine: Engine) -> int:
    with engine.connect() as connection:
        return roll_up(connection, BATCH)
