"""The shared timer stops once its step returns ``False``."""

from __future__ import annotations

import asyncio

from web_router_gateway.periodic import every


async def test_a_step_that_returns_false_stops_the_timer() -> None:
    ran: list[bool] = []

    def step() -> bool:
        ran.append(False)
        return False

    async with asyncio.timeout(5):
        await every(0.01, step, what="run the step", at_start=True)
    assert ran == [False]
