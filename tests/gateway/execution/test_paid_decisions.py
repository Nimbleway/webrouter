"""A priced decider's decision is held on its own just before it is asked, and settled once, whatever comes next.

``vendor-a`` costs 0.001 and ``vendor-b`` 0.002. The decider costs 0.0005 and ranks ``vendor-b`` first, so the
call's first hold (``vendor-a``'s) leaves ``vendor-b`` to hold its own.
"""

from __future__ import annotations

import asyncio
import contextlib
import threading
import time
from collections.abc import Iterator, Mapping
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select
from tests.candidates_helpers import Shown
from tests.fixtures.fake_provider import FakeVendor
from tests.fixtures.fake_provider.providers import FakeSearch
from tests.gateway.execution.conftest import KEYS, SET, TEAM, WIDE, Rig, config, new_id, search
from tests.gateway.execution.test_usage import usage
from tests.gateway.isolation.accounts import config as router_config
from tests.gateway.isolation.gateway_adapter import GatewayPool

from web_router import AsyncWebRouter, RouteDecision
from web_router.exceptions_typed import InvalidParameterError
from web_router.routing.registry import register_router, unregister_router
from web_router_gateway.api.registry import failure_of
from web_router_gateway.config.routers import router_arguments
from web_router_gateway.execution import ExecutionCode, ExecutionError, dispatch
from web_router_gateway.execution.attempt_holds import AttemptHolds
from web_router_gateway.requests import ClaimCode, ClaimError
from web_router_gateway.routing.priced import DecisionNotHeldError, Priced
from web_router_gateway.storage.models import budget_reservations, spend_events

DECIDER = "mock-decider"
PRICE = 0.0005


class AsyncShown(Shown):
    async def aroute(self, req: Any) -> RouteDecision:
        return self.route(req)


FORMS = {
    "route": lambda shown: shown,
    "aroute": lambda shown: SimpleNamespace(aroute=shown.aroute),
    "function": lambda shown: shown.route,
    "coroutine": lambda shown: shown.aroute,
}
"""Each form a router takes: an object with ``route`` or only ``aroute``, a plain function, a coroutine function."""


def _install(rig: Rig, form: str) -> AsyncShown:
    shown = AsyncShown(RouteDecision(attempts=["search:vendor-b"]))
    register_router(DECIDER, lambda: FORMS[form](shown))

    def routed(backend_keys: Mapping[str, str]) -> AsyncWebRouter:
        priced = router_arguments(DECIDER, {"decision_cost_usd": PRICE}, None)
        return AsyncWebRouter(provider_config=router_config(backend_keys), use_environment=False, **priced)

    rig.pool.close()
    rig.pool = GatewayPool({SET: KEYS}, routed).pool
    return shown


@pytest.fixture
def decider(rig: Rig) -> Iterator[Shown]:
    yield _install(rig, "route")
    unregister_router(DECIDER)


@pytest.mark.parametrize("form", ["aroute", "function", "coroutine"])
async def test_each_form_of_router_is_asked_once_its_decision_is_held(rig: Rig, form: str) -> None:
    shown = _install(rig, form)
    try:
        done = await rig.executor().run(WIDE, search("call"), request_id=new_id())
    finally:
        unregister_router(DECIDER)
    assert done.response.provider == "vendor-b" and len(shown.reqs) == 1 and done.charged_micros == 500


def _budget(limit_usd: float) -> Any:
    return config(teams=[{"id": TEAM, "budgets": [{"limit_usd": limit_usd, "period": "day"}]}])


def _holds(rig: Rig) -> dict[str, tuple[str, int | None]]:
    columns = (budget_reservations.c.id, budget_reservations.c.state, budget_reservations.c.actual_micros)
    with rig.engine.connect() as connection, connection.begin():
        return {row.id: (row.state, row.actual_micros) for row in connection.execute(select(*columns))}


def _vendor_holds(rig: Rig) -> set[str]:
    return {state for name, (state, _) in _holds(rig).items() if ":decision:" not in name}


def _decided(rig: Rig) -> list[tuple[str, int]]:
    query = select(spend_events.c.reservation_id, spend_events.c.amount_micros)
    with rig.engine.connect() as connection, connection.begin():
        return [tuple(row) for row in connection.execute(query.where(spend_events.c.outcome == "decided"))]


async def test_a_routed_call_holds_its_decision_apart_and_settles_it(rig: Rig, decider: Shown) -> None:
    request_id = new_id()
    done = await rig.executor().run(WIDE, search("call"), request_id=request_id)

    assert done.response.provider == "vendor-b" and len(decider.reqs) == 1
    assert done.charged_micros == 500  # the vendor answered free: the decision is what the call cost
    assert _holds(rig)[f"{request_id}:decision:0"] == ("settled", 500)
    assert _decided(rig) == [(f"{request_id}:decision:0", 500)]
    assert usage(rig, TEAM) == [(None, "decided", 1, 500, 0), ("vendor-b", "answered", 1, 0, 0)]


async def test_a_decision_is_settled_once_when_the_call_is_then_refused(
    rig: Rig, decider: Shown, vendor: FakeVendor
) -> None:
    request_id = new_id()  # 0.001 held, then 0.0005 for the decision: vendor-b's 0.002 does not fit 0.002
    with pytest.raises(ExecutionError) as refused:
        await rig.executor(_budget(0.002)).run(WIDE, search("call"), request_id=request_id)

    assert refused.value.code is ExecutionCode.BUDGET_TEMPORARILY_RESERVED and not vendor.ledger.calls
    assert "routing decision was billed" in refused.value.message and not refused.value.retryable
    assert len(decider.reqs) == 1
    assert _decided(rig) == [(f"{request_id}:decision:0", 500)]


def _refuse_unsent(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_: Any) -> Any:
        raise InvalidParameterError("query", "refused before it is sent")

    async def arefuse(*_: Any) -> Any:
        refuse()

    monkeypatch.setattr(FakeSearch, "_search", refuse)
    monkeypatch.setattr(FakeSearch, "_asearch", arefuse)


async def test_a_decision_is_settled_when_every_backend_refuses_the_request_unsent(
    rig: Rig, decider: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    _refuse_unsent(monkeypatch)
    request_id, executor = new_id(), rig.executor()
    with pytest.raises(InvalidParameterError) as refused:
        await executor.run(WIDE, search("call"), request_id=request_id, retry_key="once")
    with pytest.raises(ClaimError) as retried:  # the decision was billed: a retry is not decided and billed again
        await executor.run(WIDE, search("call"), request_id=new_id(), retry_key="once")
    assert "routing decision was billed" in (told := failure_of(refused.value)).message and not told.may_retry
    assert retried.value.code is ClaimCode.ALREADY_COMPLETED  # known: not "may have reached the vendor"

    assert len(decider.reqs) == 1 and _decided(rig) == [(f"{request_id}:decision:0", 500)]
    assert _vendor_holds(rig) == {"released"}  # vendor-b's own hold too, which the call took before it refused


async def test_a_cancel_while_an_unsent_call_settles_still_gives_back_its_vendor_holds(
    rig: Rig, decider: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    _refuse_unsent(monkeypatch)
    settling, settle = threading.Event(), dispatch.settle_unsent
    monkeypatch.setattr(dispatch, "settle_unsent", lambda *args: (settling.set(), time.sleep(0.2), settle(*args)))
    request_id = new_id()
    running = asyncio.create_task(rig.executor().run(WIDE, search("call"), request_id=request_id))
    await asyncio.to_thread(settling.wait)
    running.cancel()
    with pytest.raises(InvalidParameterError):  # the refusal, not the cancel: the claim is freed as unsent
        await running

    assert _vendor_holds(rig) == {"released"} and _decided(rig) == [(f"{request_id}:decision:0", 500)]


@pytest.mark.parametrize("grows", [True, False], ids=["then sent", "then refused as its first hold grows"])
async def test_a_decision_held_but_never_asked_is_given_back(
    rig: Rig, decider: Shown, monkeypatch: pytest.MonkeyPatch, grows: bool
) -> None:
    held, refused = AttemptHolds.decide, ExecutionError(ExecutionCode.BUDGET_TEMPORARILY_RESERVED)
    monkeypatch.setattr(AttemptHolds, "decide", lambda self, price: held(self, price) and None)  # held, then stopped
    if not grows:
        monkeypatch.setattr(AttemptHolds, "_first", lambda self, *_: self._stop(refused))
    request_id = new_id()
    with pytest.raises(ExecutionError) if not grows else contextlib.nullcontext():
        assert (await rig.executor().run(WIDE, search("call"), request_id=request_id)).charged_micros == 0

    assert not decider.reqs and _holds(rig)[f"{request_id}:decision:0"][0] == "released"
    assert all(amount == 0 for _, amount in _decided(rig))


async def test_a_decision_the_budget_cannot_hold_is_never_asked(rig: Rig, decider: Shown, vendor: FakeVendor) -> None:
    request_id = new_id()  # 0.001 held for vendor-a leaves less than the decision's 0.0005
    done = await rig.executor(_budget(0.0012)).run(WIDE, search("call"), request_id=request_id)

    assert not decider.reqs and done.response.provider == "vendor-a"
    assert f"{request_id}:decision:0" not in _holds(rig) and not _decided(rig)


async def test_a_priced_router_with_no_call_in_force_is_never_asked() -> None:
    shown = Shown(RouteDecision(attempts=["search:vendor-b"]))
    with pytest.raises(DecisionNotHeldError):
        await Priced(shown, PRICE).aroute(None)  # type: ignore[arg-type]
    assert not shown.reqs
