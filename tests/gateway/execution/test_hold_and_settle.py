"""How much each attempt holds, a request id held twice, and settling a call that sent nothing or met a broken store."""

from __future__ import annotations

import asyncio
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Event
from typing import Any

import pytest
from sqlalchemy import create_engine, select
from tests.fixtures.fake_provider import FakeVendor
from tests.gateway.execution.conftest import WIDE, Rig, config, new_id, search

from web_router import AsyncWebRouter, ExtractRequest
from web_router.routing import CostEstimate, PriceSnapshot
from web_router.routing import settlement as library_settlement
from web_router.routing.contract import Candidate
from web_router_gateway.execution import ExecutionCode, ExecutionError, Grant
from web_router_gateway.execution.attempt_holds import AttemptHolds
from web_router_gateway.execution.hold import Hold, plan_hold, reserve_hold
from web_router_gateway.execution.settlement import Settled, settle_call
from web_router_gateway.storage.models import budget_reservations, budget_windows, spend_events

NOW = datetime(2026, 3, 4, 12, tzinfo=UTC)


def estimate(*prices: float | None) -> CostEstimate:
    candidates = tuple(Candidate(tool="search", provider=f"vendor-{n}", est_cost_usd=p) for n, p in enumerate(prices))
    unpriced = tuple(c.provider for c in candidates if c.est_cost_usd is None)
    return CostEstimate(
        tool="search", candidates=candidates, expected_usd=None, upper_bound_usd=None,
        unpriced=unpriced, planning_usd=0.0, routed=False, router_may_set=(), price_version=None,
    )  # fmt: skip


def holds(request_id: str) -> AttemptHolds:
    return AttemptHolds(Hold(1000, None), request_id, lambda *_: None)


def test_the_first_hold_is_the_first_attempt_and_a_flat_price_stands_in_for_an_unpriced_one() -> None:
    hold = plan_hold(estimate(0.001, None), Grant("set"), "flat:0.005")
    assert (hold.micros, hold.attempt_micros("search:vendor-1"), hold.cap) == (1000, 5000, None)


def test_an_attempt_holds_no_more_than_the_per_call_cap() -> None:
    hold = plan_hold(estimate(0.001, 0.009), Grant("set", max_cost_micros=4000), "deny")
    assert (hold.micros, hold.attempt_micros("search:vendor-1")) == (1000, 4000)


def test_the_first_hold_skips_a_backend_above_the_cap() -> None:
    hold = plan_hold(estimate(0.005, 0.002), Grant("set", max_cost_micros=3000), "deny")
    assert (hold.micros, hold.skips("search:vendor-0"), hold.skips("search:vendor-1")) == (2000, True, False)


def test_deny_plans_the_default_extract_chain_on_a_priced_backend_and_passes_over_an_unpriced_one() -> None:
    chain = AsyncWebRouter().estimate(ExtractRequest(urls=["https://example.com"]), provider="auto")
    hold = plan_hold(chain, Grant("set"), "deny")
    unpriced = [one.id for one in chain.candidates if one.est_cost_usd is None]
    first = next(one.est_cost_usd for one in chain.candidates if one.est_cost_usd is not None)
    assert unpriced and all(hold.skips(one) for one in unpriced)
    assert hold.micros == round(first * 1_000_000)


def test_a_chain_with_no_priced_backend_is_denied() -> None:
    with pytest.raises(ExecutionError) as caught:
        plan_hold(estimate(None, None), Grant("set"), "deny")
    assert (caught.value.status, caught.value.code) == (422, ExecutionCode.UNPRICED_DENIED)


def test_an_attempt_the_estimate_never_listed_holds_the_dearest_price() -> None:
    hold = plan_hold(estimate(0.001, 0.003), Grant("set"), "deny")
    assert hold.attempt_micros("search:other") == 3000


def test_a_call_that_holds_nothing_still_holds_one_micro_dollar() -> None:
    assert plan_hold(estimate(None), Grant("set"), "unmetered").micros == 1


def test_a_call_with_no_candidate_is_refused() -> None:
    with pytest.raises(ExecutionError) as caught:
        plan_hold(estimate(), Grant("set"), "deny")
    assert caught.value.code is ExecutionCode.PROVIDER_ERROR


def test_a_request_id_held_twice_is_refused(rig: Rig) -> None:
    reserve_hold(rig.engine, config(), WIDE, "same-id", 1000, NOW)
    with pytest.raises(ExecutionError) as caught:
        reserve_hold(rig.engine, config(), WIDE, "same-id", 1000, NOW)
    assert (caught.value.status, caught.value.code) == (409, ExecutionCode.DUPLICATE_REQUEST_ID)


def test_a_call_that_sent_nothing_is_released_not_billed(rig: Rig) -> None:
    reserve_hold(rig.engine, config(), WIDE, "sent-nothing", 1000, NOW)
    settle_call(rig.engine, WIDE, "sent-nothing", Settled("search", None, (), 1000, 0), holds("sent-nothing"))
    with rig.engine.connect() as connection, connection.begin():
        state = connection.execute(select(budget_reservations.c.state)).scalar_one()
        kind = connection.execute(select(spend_events.c.kind)).scalar_one()
    assert (state, kind) == ("released", "release")


def test_a_broken_store_at_settlement_is_a_503() -> None:
    gone = create_engine("sqlite:////nonexistent-folder/gateway.sqlite3")
    with pytest.raises(ExecutionError) as caught:
        settle_call(gone, WIDE, "any-id", Settled("search", None, (), 1000, 0), holds("any-id"))
    assert (caught.value.status, caught.value.code) == (503, ExecutionCode.SETTLEMENT_UNAVAILABLE)


async def test_a_call_that_breaks_after_sending_is_still_billed(
    rig: Rig, vendor: FakeVendor, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = AsyncWebRouter.search

    async def sent_then_broke(self: AsyncWebRouter, *args: object, **kwargs: object) -> object:
        await original(self, *args, **kwargs)  # type: ignore[arg-type]
        raise RuntimeError("broke after the vendor answered")

    monkeypatch.setattr(AsyncWebRouter, "search", sent_then_broke)
    with pytest.raises(RuntimeError):
        await rig.executor().run(WIDE, search("call"), request_id=new_id())
    with rig.engine.connect() as connection, connection.begin():
        state = connection.execute(select(budget_reservations.c.state)).scalar_one()
    assert len(vendor.ledger.calls) == 1 and state == "settled"


@pytest.mark.parametrize("overrides", [{}, {("search", "vendor-a", None): 0.005}], ids=["flat", "priced"])
async def test_a_flat_priced_backend_whose_answer_states_no_cost_is_billed_the_flat_price(
    rig: Rig, vendor: FakeVendor, monkeypatch: pytest.MonkeyPatch, overrides: dict[object, float]
) -> None:
    monkeypatch.setattr(library_settlement, "_stated", lambda _: None)
    team = [{"id": "research", "budgets": [{"limit_usd": 0.01, "period": "day"}]}]
    gateway = config(teams=team, policy={"default": {"unpriced": "flat:0.005"}})
    executor = rig.executor(gateway, prices=lambda: PriceSnapshot(version="v", overrides=overrides))
    outcomes = []
    for _ in range(5):
        try:
            await executor.run(WIDE, search("call", provider="vendor-a"), request_id=new_id())
            outcomes.append(200)
        except ExecutionError as error:
            outcomes.append(error.status)
    with rig.engine.connect() as connection, connection.begin():
        spent = connection.execute(select(budget_windows.c.spent_micros).where(budget_windows.c.hard)).scalar_one()
    assert (outcomes, spent, len(vendor.ledger.calls)) == ([200, 200, 402, 402, 402], 10_000, 2)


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
