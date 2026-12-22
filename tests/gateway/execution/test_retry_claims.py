"""A retry key runs a paid call once; a refused retry gives its hold back; success waits for the committed bill."""

from __future__ import annotations

import asyncio
import threading
import time
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import Mock

import pytest
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from tests.fixtures.fake_provider import FakeVendor, Step
from tests.gateway.execution.conftest import GRANTS, MASTER, WIDE, Rig, config, new_id, prices, search

from web_router_gateway.budgets import post_verified
from web_router_gateway.budgets.recovery import recover_orphans
from web_router_gateway.execution import ExecutionCode, ExecutionError, Executor
from web_router_gateway.execution import dispatch as dispatch_module
from web_router_gateway.execution import hold as hold_module
from web_router_gateway.execution import pipeline as pipeline_module
from web_router_gateway.execution import settlement as settlement_module
from web_router_gateway.execution.hold import reserve_hold
from web_router_gateway.requests import ClaimCode, ClaimError, ClaimStore, RequestDigester
from web_router_gateway.storage.events import record
from web_router_gateway.storage.models import budget_reservations, budget_windows, spend_events


def ledger(rig: Rig) -> tuple[list[str], list[int], int]:
    """Each hold's state, each window's held amount, and how many spend events exist."""
    with rig.engine.connect() as connection, connection.begin():
        states = list(connection.execute(select(budget_reservations.c.state)).scalars())
        reserved = list(connection.execute(select(budget_windows.c.reserved_micros)).scalars())
        events = len(connection.execute(select(spend_events.c.id)).all())
    return sorted(states), reserved, events


async def cancel_while_reserving(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, request_id: str, fail: Exception | None = None
) -> None:
    """Run a call and cancel it while its hold is still being placed, then let the hold land, or the store ``fail``."""
    started, gate = threading.Event(), threading.Event()

    def slow_reserve(*args: Any) -> None:
        started.set()
        gate.wait(5)
        if fail is not None:
            monkeypatch.setattr(hold_module, "windows_for", Mock(side_effect=fail))
        reserve_hold(*args)

    monkeypatch.setattr(pipeline_module, "reserve_hold", slow_reserve)
    task = asyncio.create_task(rig.executor().run(WIDE, search("call"), request_id=request_id))
    await asyncio.to_thread(started.wait, 5)
    task.cancel()
    await asyncio.sleep(0)
    gate.set()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_a_retried_key_is_paid_once_and_its_second_hold_given_back(rig: Rig, vendor: FakeVendor) -> None:
    executor = rig.executor()
    await executor.run(WIDE, search("call"), request_id=new_id(), retry_key="retry-1")

    with pytest.raises(ClaimError) as again:
        await executor.run(WIDE, search("call"), request_id=new_id(), retry_key="retry-1")

    assert again.value.code is ClaimCode.ALREADY_COMPLETED
    assert [call.provider for call in vendor.ledger.calls] == ["vendor-a"]
    assert ledger(rig) == (["released", "settled"], [0], 2)


async def test_success_is_answered_only_after_the_bill_commits(
    rig: Rig, vendor: FakeVendor, monkeypatch: pytest.MonkeyPatch
) -> None:
    def store_down(*_: object) -> None:
        raise ExecutionError(ExecutionCode.SETTLEMENT_UNAVAILABLE)

    monkeypatch.setattr(dispatch_module, "settle_call", store_down)
    executor = rig.executor()
    with pytest.raises(ExecutionError) as failed:
        await executor.run(WIDE, search("call"), request_id=new_id(), retry_key="retry-2")
    with pytest.raises(ClaimError) as again:
        await executor.run(WIDE, search("call"), request_id=new_id(), retry_key="retry-2")

    assert (failed.value.status, failed.value.code) == (503, ExecutionCode.SETTLEMENT_UNAVAILABLE)
    assert again.value.code is ClaimCode.OUTCOME_UNCERTAIN
    assert len(vendor.ledger.calls) == 1
    assert ledger(rig)[0] == ["held", "released"]  # the sent call's hold is left for orphan recovery


async def test_a_call_cancelled_while_its_hold_lands_gives_the_hold_back(
    rig: Rig, vendor: FakeVendor, monkeypatch: pytest.MonkeyPatch
) -> None:
    await cancel_while_reserving(rig, monkeypatch, new_id())

    assert not vendor.ledger.calls
    assert ledger(rig)[:2] == (["released"], [0])


async def test_a_cancelled_duplicate_leaves_the_first_calls_hold_and_logs_nothing(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    reserve_hold(rig.engine, config(), WIDE, "taken-id", 1000, datetime.now(UTC))
    await cancel_while_reserving(rig, monkeypatch, "taken-id")

    assert ledger(rig)[:2] == (["held"], [1000])
    assert not [record for record in caplog.records if "hold may have landed" in record.message]


async def test_a_cancelled_hold_that_failed_to_land_is_logged(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    await cancel_while_reserving(rig, monkeypatch, new_id(), fail=OperationalError("reserve", {}, Exception("down")))

    assert [record.exc_info is not None for record in caplog.records if "hold may have landed" in record.message] == [
        True
    ]


def crashed(rig: Rig, retry_key: str, *, recovered: bool = False) -> tuple[Executor, str]:
    """A call claimed ``retry_key`` and died before sending; ``recovered``: orphan recovery charged its hold.

    Returns an executor whose claim store reads the clock two hours on, past the claim's lease, and the dead call's id.
    """
    call, dead = search("call"), new_id()
    reserve_hold(rig.engine, config(), WIDE, dead, 1000, datetime.now(UTC))
    body = {"method": call.method, "provider": call.provider, "params": call.params}
    rig.claims().claim(WIDE, "search", retry_key, body, dead)
    if recovered:
        with rig.engine.connect() as connection:
            assert recover_orphans(connection, int(time.time()) + 7200, sink=record) == [dead]
    later = ClaimStore(rig.engine, RequestDigester((MASTER,)), now=lambda: datetime.now(UTC) + timedelta(hours=2))
    return Executor(config(), rig.pool, rig.engine, later, grants=lambda p: GRANTS[p.kid], prices=prices), dead


async def test_a_resumed_claim_bills_its_own_hold_and_gives_the_crashed_one_back(rig: Rig, vendor: FakeVendor) -> None:
    executor, dead = crashed(rig, "retry-3")
    retried = new_id()
    await executor.run(WIDE, search("call"), request_id=retried, retry_key="retry-3")

    with rig.engine.connect() as connection, connection.begin():
        states = dict(connection.execute(select(budget_reservations.c.id, budget_reservations.c.state)).all())
    assert states == {dead: "released", retried: "settled"}
    assert len(vendor.ledger.calls) == 1


async def test_a_resumed_claim_takes_back_recoverys_assumed_charge_and_bills_once(rig: Rig, vendor: FakeVendor) -> None:
    executor, dead = crashed(rig, "retry-4", recovered=True)
    vendor.script("vendor-a", "search", Step.ok(0.001))
    await executor.run(WIDE, search("call"), request_id=new_id(), retry_key="retry-4")

    with rig.engine.connect() as connection, connection.begin():
        spent = connection.execute(select(budget_windows.c.spent_micros)).scalars().all()
        crashed_events = connection.execute(
            select(spend_events.c.kind, spend_events.c.amount_micros).where(spend_events.c.reservation_id == dead)
        ).all()
    assert spent == [1000] and len(vendor.ledger.calls) == 1
    assert sorted(crashed_events) == [("settle", 1000), ("verify", -1000)]


async def test_a_resumed_claim_whose_crashed_hold_was_verified_is_not_sent_again(rig: Rig, vendor: FakeVendor) -> None:
    """A confirmed charge on the crashed call's hold means sending the retry would bill the call twice."""
    executor, dead = crashed(rig, "retry-6", recovered=True)
    with rig.engine.connect() as connection:
        assert post_verified(connection, dead, 1000)
    retried = new_id()
    with pytest.raises(ClaimError) as refused:
        await executor.run(WIDE, search("call"), request_id=retried, retry_key="retry-6")

    second = new_id()
    with pytest.raises(ClaimError) as again:
        await executor.run(WIDE, search("call"), request_id=second, retry_key="retry-6")

    assert (refused.value.code, refused.value.status) == (ClaimCode.ALREADY_COMPLETED, 409)
    assert again.value.code is ClaimCode.ALREADY_COMPLETED and not vendor.ledger.calls
    with rig.engine.connect() as connection, connection.begin():
        states = dict(connection.execute(select(budget_reservations.c.id, budget_reservations.c.state)).all())
    assert states == {dead: "settled", retried: "released", second: "released"}


async def test_a_resumed_claim_whose_crashed_hold_cannot_be_read_is_not_sent(
    rig: Rig, vendor: FakeVendor, monkeypatch: pytest.MonkeyPatch
) -> None:
    executor, _ = crashed(rig, "retry-5")

    def broken(*args: Any, **kwargs: Any) -> bool:
        raise OperationalError("release", None, Exception("store down"))

    monkeypatch.setattr(settlement_module, "release", broken)
    with pytest.raises(ExecutionError) as refused:
        await executor.run(WIDE, search("call"), request_id=new_id(), retry_key="retry-5")

    assert (refused.value.status, refused.value.code) == (503, ExecutionCode.BUDGET_STORE_UNAVAILABLE)
    assert not vendor.ledger.calls
    monkeypatch.undo()
    await executor.run(WIDE, search("call"), request_id=new_id(), retry_key="retry-5")
    assert len(vendor.ledger.calls) == 1
