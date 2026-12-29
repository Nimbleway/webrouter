"""A call cancelled after its provider answered is still billed: its settlement runs whatever the request does."""

from __future__ import annotations

import asyncio
from concurrent.futures import Future, ThreadPoolExecutor
from threading import Event
from typing import Any

import pytest
from sqlalchemy import select
from tests.fixtures.fake_provider import FakeVendor
from tests.gateway.execution.conftest import WIDE, Rig, new_id, search

from web_router import AsyncWebRouter
from web_router_gateway.execution.settlement import settle_call
from web_router_gateway.storage.models import budget_reservations


async def test_a_call_cancelled_mid_provider_is_still_billed(
    rig: Rig, vendor: FakeVendor, monkeypatch: pytest.MonkeyPatch
) -> None:
    original, answered = AsyncWebRouter.search, asyncio.Event()

    async def answered_then_hung(self: AsyncWebRouter, *args: object, **kwargs: object) -> object:
        await original(self, *args, **kwargs)  # type: ignore[arg-type]
        answered.set()
        return await asyncio.Event().wait()

    monkeypatch.setattr(AsyncWebRouter, "search", answered_then_hung)
    task = asyncio.create_task(rig.executor().run(WIDE, search("call"), request_id=new_id()))
    await answered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    with rig.engine.connect() as connection, connection.begin():
        state = connection.execute(select(budget_reservations.c.state)).scalar_one()
    assert len(vendor.ledger.calls) == 1 and state == "settled"


class CountingPool(ThreadPoolExecutor):
    """One worker, noting each function handed to it."""

    def __init__(self) -> None:
        super().__init__(max_workers=1)
        self.functions: list[object] = []

    def submit(self, fn: Any, /, *args: Any, **kwargs: Any) -> Future[Any]:
        self.functions.append(getattr(fn, "args", (fn,))[0])  # to_thread hands over a partial of ctx.run
        return super().submit(fn, *args, **kwargs)


async def test_a_call_cancelled_while_its_settlement_waits_for_a_thread_is_still_billed(
    rig: Rig, vendor: FakeVendor, monkeypatch: pytest.MonkeyPatch
) -> None:
    loop, pool, busy = asyncio.get_running_loop(), CountingPool(), Event()
    loop.set_default_executor(pool)
    original = AsyncWebRouter.search

    async def answer_then_fill_the_pool(self: AsyncWebRouter, *args: object, **kwargs: object) -> object:
        response = await original(self, *args, **kwargs)  # type: ignore[arg-type]
        loop.run_in_executor(None, busy.wait)
        return response

    monkeypatch.setattr(AsyncWebRouter, "search", answer_then_fill_the_pool)
    task = asyncio.create_task(rig.executor().run(WIDE, search("call"), request_id=new_id()))
    while settle_call not in pool.functions:  # queued behind the busy worker
        await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    busy.set()
    await loop.run_in_executor(None, lambda: None)  # after the settlement, on the one worker
    with rig.engine.connect() as connection, connection.begin():
        assert connection.execute(select(budget_reservations.c.state)).scalar_one() == "settled"
