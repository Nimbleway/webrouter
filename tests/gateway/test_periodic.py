"""The shared timer stops once its step returns ``False``, and a stop does not wait for a stuck step."""

from __future__ import annotations

import asyncio
import threading

import pytest

from web_router_gateway import periodic
from web_router_gateway.periodic import every


async def test_a_step_that_returns_false_stops_the_timer() -> None:
    ran: list[bool] = []

    def step() -> bool:
        ran.append(False)
        return False

    async with asyncio.timeout(5):
        await every(0.01, step, what="run the step", at_start=True)
    assert ran == [False]


async def test_a_stop_gives_up_on_a_stuck_step(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(periodic, "STOP_SECONDS", 0.1)
    started, release = threading.Event(), threading.Event()

    def step() -> None:
        started.set()
        release.wait(10)

    timer = asyncio.create_task(every(60, step, what="run the step", at_start=True, server_job=True))
    await asyncio.to_thread(started.wait, 5)
    timer.cancel()
    await asyncio.wait([timer], timeout=5)
    release.set()
    assert timer.cancelled()
    assert periodic.MSG_GAVE_UP % "run the step" in caplog.text
