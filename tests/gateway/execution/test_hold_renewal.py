"""A running call renews its holds, so orphan recovery leaves them; a call it charged anyway settles at its cost."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest
from sqlalchemy import Connection, select, update
from sqlalchemy.exc import OperationalError
from tests.fixtures.fake_provider import FakeVendor, Step
from tests.gateway.execution.conftest import WIDE, Rig, new_id, search

from web_router import AsyncWebRouter
from web_router_gateway.budgets import ORPHAN_GRACE_SECONDS, recover_orphans
from web_router_gateway.execution import Executed, attempt_holds, hold, pipeline
from web_router_gateway.execution.constants import HOLD_RENEW_SECONDS, HOLD_SECONDS
from web_router_gateway.storage.events import record
from web_router_gateway.storage.models import budget_reservations as holds
from web_router_gateway.storage.models import budget_windows, spend_events

SHORT_HOLD = 2
"""A hold's life in these tests, so a call outlives it in seconds."""
RENEWED_SECONDS, FALLBACK_SECONDS = 3600, 1.0
"""How far a renewal pushes a hold out in the fallback test, past the reserve's own life, and how long ``vendor-b``
takes, so the call's renewal runs while it holds both."""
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
        while time.time() < first_expiry + SHORT_HOLD + 1:  # past what one renewal alone would have bought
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


def test_a_call_renews_its_holds_well_before_they_expire() -> None:
    assert HOLD_RENEW_SECONDS <= HOLD_SECONDS / 3


@pytest.mark.parametrize("recovered", [False, True], ids=["both-held", "first-charged-by-recovery"])
async def test_a_call_on_its_fallback_renews_every_hold_it_still_holds(
    rig: Rig, vendor: FakeVendor, monkeypatch: pytest.MonkeyPatch, recovered: bool
) -> None:
    monkeypatch.setattr(attempt_holds, "HOLD_SECONDS", RENEWED_SECONDS)
    monkeypatch.setattr(pipeline, "HOLD_RENEW_SECONDS", 0.05)
    vendor.script("vendor-a", "search", Step.fail(503))
    vendor.script("vendor-b", "search", Step.ok(delay_s=FALLBACK_SECONDS))
    request_id, before = new_id(), attempt_holds.AttemptHolds.before

    def falling_back(self: attempt_holds.AttemptHolds, attempt: Any) -> bool:
        """Just before the fallback's hold: recovery may charge the first; then its expiry is reset, to see it move."""
        fallback = self.taken[0].attempt is not None and len(self.taken) == 1
        if fallback and recovered:
            assert _recover(rig, int(time.time()) + RENEWED_SECONDS + ORPHAN_GRACE_SECONDS + 1) == [request_id]
        allowed = before(self, attempt)
        if fallback:
            with rig.engine.begin() as connection:
                connection.execute(update(holds).where(holds.c.id == request_id).values(expires_at=0))
        return allowed

    monkeypatch.setattr(attempt_holds.AttemptHolds, "before", falling_back)
    await rig.executor().run(WIDE, search("call"), request_id=request_id)
    with rig.engine.connect() as connection:
        rows = connection.execute(select(holds.c.id, holds.c.assumed).order_by(holds.c.id)).all()
    assert [tuple(row) for row in rows] == [(request_id, recovered), (f"{request_id}:1", False)]
    assert _expiries(rig) == [not recovered, True]  # the fallback's hold too, even once recovery charged the first


def _expiries(rig: Rig) -> list[bool]:
    """Whether each of the call's holds, in id order, was last renewed in the fallback test."""
    renewed = int(time.time()) + RENEWED_SECONDS - 10
    with rig.engine.connect() as connection:
        return [int(e) > renewed for e in connection.execute(select(holds.c.expires_at).order_by(holds.c.id)).scalars()]
