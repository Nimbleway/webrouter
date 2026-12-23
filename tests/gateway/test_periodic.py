"""The shared timer stops on a step's ``False`` and on nothing else that reads as false."""

from __future__ import annotations

import asyncio

from web_router_gateway.periodic import every


async def test_a_step_that_returns_false_stops_the_timer_and_one_that_returns_zero_does_not() -> None:
    results = iter([0, None, False])
    ran: list[object] = []

    def step() -> object:
        ran.append(next(results))
        return ran[-1]

    async with asyncio.timeout(5):
        await every(0.01, step, what="run the step", at_start=True)
    assert ran == [0, None, False]
