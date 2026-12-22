"""A running call renews its holds, so orphan recovery leaves them; a call it charged anyway settles at its cost."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from sqlalchemy import Connection, select
from sqlalchemy.exc import OperationalError
from tests.fixtures.fake_provider import FakeVendor, Step
from tests.gateway.execution.conftest import WIDE, Rig, new_id, search

from web_router import AsyncWebRouter
from web_router_gateway.budgets import ORPHAN_GRACE_SECONDS, recover_orphans
from web_router_gateway.execution import Executed, attempt_holds, hold, pipeline
from web_router_gateway.storage.events import record
from web_router_gateway.storage.models import budget_reservations as holds
from web_router_gateway.storage.models import budget_windows, spend_events

SHORT_HOLD = 2
"""A hold's life in these tests, so a call outlives it in seconds."""
BILLED_USD, BILLED_MICROS = 0.0042, 4200
"""What the vendor bills, above the 0.001 list price the call holds, so recovery's charge is wrong until corrected."""


@asynccontextmanager
async def stalled(rig: Rig, request_id: str, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[asyncio.Task[Executed]]:
    """Run a search whose backend waits for the block to end; the call has answered once the block has ended."""
    original, started, go = AsyncWebRouter.search, asyncio.Event(), asyncio.Event()

    async def waiting(self: AsyncWebRouter, *args: object, **kwargs: object) -> object:
        started.set()
        await go.wait()
        return await original(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(AsyncWebRouter, "search", waiting)
    call = asyncio.create_task(rig.executor().run(WIDE, search("call"), request_id=request_id))
    await started.wait()
    yield call
    go.set()
    await call


def _recover(rig: Rig, now: int) -> list[str]:
    with rig.engine.connect() as connection:
        return recover_orphans(connection, now, sink=record)


def _expiry(connection: Connection, request_id: str) -> int:
    return int(connection.execute(select(holds.c.expires_at).where(holds.c.id == request_id)).scalar_one())


async def test_a_call_that_outlives_its_hold_keeps_it_when_recovery_runs(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    for module in (attempt_holds, hold):
        monkeypatch.setattr(module, "HOLD_SECONDS", SHORT_HOLD)
    monkeypatch.setattr(pipeline, "HOLD_RENEW_SECONDS", SHORT_HOLD / 3)
    request_id = new_id()
    async with stalled(rig, request_id, monkeypatch):
        with rig.engine.connect() as connection:
            first_expiry = _expiry(connection, request_id)
        while time.time() < first_expiry + 1:  # the first expiry has passed
            await asyncio.sleep(0.05)
        recovered = _recover(rig, int(time.time()) + ORPHAN_GRACE_SECONDS)
    assert recovered == []
    with rig.engine.connect() as connection:
        row = connection.execute(select(holds.c.state, holds.c.assumed).where(holds.c.id == request_id)).one()
    assert tuple(row) == ("settled", False)


async def test_a_call_settling_after_recovery_charged_it_ends_at_its_actual_cost_once(
    rig: Rig, vendor: FakeVendor, monkeypatch: pytest.MonkeyPatch
) -> None:
    vendor.script("vendor-a", "search", Step.ok(BILLED_USD))
    request_id = new_id()
    async with stalled(rig, request_id, monkeypatch) as call:
        with rig.engine.connect() as connection:
            expiry = _expiry(connection, request_id)
        assert _recover(rig, expiry + ORPHAN_GRACE_SECONDS + 1) == [request_id]
    executed = call.result()
    with rig.engine.connect() as connection:
        row = connection.execute(
            select(holds.c.amount_micros, holds.c.actual_micros, holds.c.assumed, holds.c.verified)
        ).one()
        events = connection.execute(select(spend_events.c.kind, spend_events.c.amount_micros)).all()
        spent = set(connection.execute(select(budget_windows.c.spent_micros)).scalars())
    estimate, actual, assumed, verified = row
    assert executed.charged_micros == actual == BILLED_MICROS and estimate < BILLED_MICROS
    assert (assumed, verified) == (True, True)
    assert sorted((str(k), int(a)) for k, a in events) == [("settle", estimate), ("verify", actual - estimate)]
    assert spent == {BILLED_MICROS}


async def test_a_short_call_renews_nothing_and_leaves_no_renewal_running(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    renewed: list[str] = []
    monkeypatch.setattr(attempt_holds, "renew", lambda _c, reservation_id, _e: renewed.append(reservation_id))
    await rig.executor().run(WIDE, search("call"), request_id=new_id())
    await asyncio.sleep(0)  # a cancelled task ends on the loop's next turn
    assert renewed == [] and asyncio.all_tasks() == {asyncio.current_task()}


async def test_a_failing_renewal_is_tried_again_and_never_fails_the_call(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    tries: list[str] = []

    def down(_connection: Connection, reservation_id: str, _expires_at: int) -> bool:
        tries.append(reservation_id)
        raise OperationalError("renew", {}, Exception("store down"))

    monkeypatch.setattr(attempt_holds, "renew", down)
    monkeypatch.setattr(pipeline, "HOLD_RENEW_SECONDS", 0.01)
    request_id = new_id()
    async with stalled(rig, request_id, monkeypatch) as call:
        async with asyncio.timeout(5):
            while len(tries) < 2:
                await asyncio.sleep(0.01)
    assert call.result().response is not None
