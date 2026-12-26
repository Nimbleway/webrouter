"""What the tests of sessions held five minutes at a time share."""

from __future__ import annotations

import asyncio

from sqlalchemy import select
from tests.gateway.browser.conftest import Clock, Stand
from tests.gateway.browser.fleet import MINUTE

from web_router_gateway.browser.session import Session
from web_router_gateway.storage.models import budget_reservations

BLOCK = 5 * MINUTE


async def goes_on(clock: Clock, session: Session, seconds: float) -> None:
    """Let ``seconds`` pass and use the session, so it is not idle."""
    clock.now += seconds

    async def nothing(_: object) -> None:
        pass

    await session.pages.run(session.id, "browser_press", nothing)
    await asyncio.sleep(0.05)


def held(stand: Stand) -> list[int]:
    """What each hold taken is for, in the order they were taken."""
    with stand.rig.engine.connect() as connection:
        rows = connection.execute(select(budget_reservations.c.id, budget_reservations.c.amount_micros))
        return [micros for _, micros in sorted(rows)]


def charges(stand: Stand) -> list[tuple[str, int | None]]:
    with stand.rig.engine.connect() as connection:
        table = budget_reservations.c
        rows = connection.execute(select(table.id, table.state, table.actual_micros))
        return [(state, charged) for _, state, charged in sorted(rows)]
