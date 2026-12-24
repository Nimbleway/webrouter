"""Pricing runs on a worker thread: other calls go on meanwhile, and a cancelled request keeps its router until then."""

from __future__ import annotations

import asyncio
import gc
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from unittest.mock import Mock

import pytest
from sqlalchemy import select
from tests.fixtures.fake_provider import FakeVendor
from tests.gateway.execution.conftest import GRANTS, WIDE, Rig, new_id, search

from web_router_gateway.config.schema_policy import PolicyRule
from web_router_gateway.execution import Call, ExecutionError, Executor
from web_router_gateway.execution.fit import Fit
from web_router_gateway.mcp import tools as tools_module
from web_router_gateway.storage.models import budget_reservations

REFUSED = Call("search", {"query": "refused", "effort": "max"}, "auto")
"""No fake has a price for this effort."""


class Paused:
    """``function``, waiting on its thread until :attr:`release` is set; ``ended`` lists what ended, in order."""

    def __init__(self, function: Any) -> None:
        self.function, self.ended = function, list[str]()
        self.entered, self.release = threading.Event(), threading.Event()

    def __call__(self, *args: Any) -> Any:
        self.entered.set()
        self.release.wait(2)
        try:
            return self.function(*args)
        finally:
            self.ended.append("pricing")


async def listed(rig: Rig) -> object:
    tools = tools_module.GatewayTools(rig.executor(), lambda key: GRANTS[key.kid], PolicyRule(), Mock())
    return await tools.listed(WIDE)


async def called(rig: Rig) -> object:
    return await rig.executor().run(WIDE, search("call"), request_id=new_id())


async def refused(rig: Rig) -> object:
    return await rig.executor().run(WIDE, REFUSED, request_id=new_id())


@pytest.mark.parametrize("cancels", [1, 2])
@pytest.mark.parametrize("request_", [listed, called, refused])
async def test_a_request_cancelled_while_priced_gives_its_router_back_after_and_sends_nothing(
    rig: Rig, vendor: FakeVendor, monkeypatch: pytest.MonkeyPatch, request_: Any, cancels: int
) -> None:
    lease = Executor.lease
    paused = Paused(tools_module.offered if request_ is listed else Fit.fitted)

    @asynccontextmanager
    async def noted(self: Executor, *args: Any) -> AsyncIterator[Any]:
        async with lease(self, *args) as router:
            try:
                yield router
            finally:
                paused.ended.append("lease")

    monkeypatch.setattr(Executor, "lease", noted)
    if request_ is listed:
        monkeypatch.setattr(tools_module, "offered", paused)
    else:
        monkeypatch.setattr(Fit, "fitted", lambda self: paused(self))
    unhandled: list[Any] = []
    asyncio.get_running_loop().set_exception_handler(lambda _, context: unhandled.append(context))
    task = asyncio.create_task(request_(rig))
    assert await asyncio.to_thread(paused.entered.wait, 2)
    for _ in range(cancels):
        task.cancel()
        await asyncio.sleep(0.02)
    assert not paused.ended and not task.done()
    paused.release.set()
    await asyncio.wait({task})
    assert task.cancelled()
    del task
    gc.collect()  # asyncio reports an exception nobody read when its task is freed
    assert paused.ended == ["pricing", "lease"] and not unhandled
    with rig.engine.connect() as connection:
        assert not vendor.ledger.calls and not connection.execute(select(budget_reservations.c.id)).all()


async def test_another_call_is_answered_while_a_refused_one_is_priced(
    rig: Rig, vendor: FakeVendor, monkeypatch: pytest.MonkeyPatch
) -> None:
    fitted = Fit.fitted
    paused = Paused(fitted)
    monkeypatch.setattr(Fit, "fitted", lambda self: paused(self) if "effort" in self.options else fitted(self))
    pricing = asyncio.create_task(refused(rig))
    assert await asyncio.to_thread(paused.entered.wait, 2)
    await called(rig)
    assert len(vendor.ledger.calls) == 1 and not paused.ended, "answered before the refusal was priced"
    paused.release.set()
    with pytest.raises(ExecutionError) as error:
        await pricing
    assert error.value.fields == ("effort",)
