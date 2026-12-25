"""A priced decider's decision is held on its own just before it is asked, and settled once, whatever comes next.

``vendor-a`` costs 0.001 and ``vendor-b`` 0.002. The decider costs 0.0005 and ranks ``vendor-b`` first, so the
call's first hold (``vendor-a``'s) leaves ``vendor-b`` to hold its own.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator, Mapping
from datetime import datetime
from types import SimpleNamespace
from typing import Any, cast

import pytest
from sqlalchemy import Engine, select
from tests.candidates_helpers import Shown
from tests.fixtures.fake_provider import FakeVendor
from tests.fixtures.fake_provider.providers import FakeSearch
from tests.gateway.execution.conftest import KEYS, SET, TEAM, WIDE, Rig, config, new_id, search
from tests.gateway.execution.test_usage import usage
from tests.gateway.isolation.accounts import config as router_config
from tests.gateway.isolation.gateway_adapter import GatewayPool

from web_router import AsyncWebRouter, RouteDecision
from web_router.exceptions_typed import InvalidParameterError
from web_router.routing import Attempt
from web_router.routing.registry import register_router, unregister_router
from web_router_gateway.config.routers import router_arguments
from web_router_gateway.execution import ExecutionCode, ExecutionError, Grant, attempt_holds
from web_router_gateway.execution.attempt_holds import AttemptHolds
from web_router_gateway.execution.hold import Hold
from web_router_gateway.routing.priced import DecisionNotHeldError, Priced
from web_router_gateway.storage.models import budget_reservations, spend_events

DECIDER = "mock-decider"
PRICE = 0.0005


class AsyncShown(Shown):
    async def aroute(self, req: Any) -> RouteDecision:
        return self.route(req)


FORMS = {"route": lambda shown: shown, "function": lambda shown: shown.route, "coroutine": lambda shown: shown.aroute}
"""Each form a router takes: an object, a plain function and a coroutine function."""


@pytest.fixture(params=[(Shown, "route"), (AsyncShown, "route"), (Shown, "function"), (AsyncShown, "coroutine")])
def decider(request: pytest.FixtureRequest, rig: Rig) -> Iterator[Shown]:
    kind, form = request.param
    shown = kind(RouteDecision(attempts=["search:vendor-b"]))
    register_router(DECIDER, lambda: FORMS[form](shown))

    def routed(backend_keys: Mapping[str, str]) -> AsyncWebRouter:
        priced = router_arguments(DECIDER, {"decision_cost_usd": PRICE}, None)
        return AsyncWebRouter(provider_config=router_config(backend_keys), use_environment=False, **priced)

    rig.pool.close()
    rig.pool = GatewayPool({SET: KEYS}, routed).pool
    yield shown
    unregister_router(DECIDER)


def _budget(limit_usd: float) -> Any:
    return config(teams=[{"id": TEAM, "budgets": [{"limit_usd": limit_usd, "period": "day"}]}])


def _holds(rig: Rig) -> dict[str, tuple[str, int | None]]:
    columns = (budget_reservations.c.id, budget_reservations.c.state, budget_reservations.c.actual_micros)
    with rig.engine.connect() as connection, connection.begin():
        return {row.id: (row.state, row.actual_micros) for row in connection.execute(select(*columns))}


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
    assert len(decider.reqs) == 1
    assert _decided(rig) == [(f"{request_id}:decision:0", 500)]


async def test_a_decision_is_settled_when_every_backend_refuses_the_request_unsent(
    rig: Rig, decider: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_: Any) -> Any:
        raise InvalidParameterError("query", "refused before it is sent")

    async def arefuse(*_: Any) -> Any:
        refuse()

    monkeypatch.setattr(FakeSearch, "_search", refuse)
    monkeypatch.setattr(FakeSearch, "_asearch", arefuse)
    request_id = new_id()
    with pytest.raises(InvalidParameterError):
        await rig.executor().run(WIDE, search("call"), request_id=request_id)

    assert len(decider.reqs) == 1 and _decided(rig) == [(f"{request_id}:decision:0", 500)]


async def test_a_decision_held_but_never_asked_is_given_back(
    rig: Rig, decider: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    held = AttemptHolds.decide
    monkeypatch.setattr(AttemptHolds, "decide", lambda self, price: held(self, price) and None)  # held, then stopped
    request_id = new_id()
    done = await rig.executor().run(WIDE, search("call"), request_id=request_id)

    assert not decider.reqs and done.charged_micros == 0 and _holds(rig)[f"{request_id}:decision:0"][0] == "released"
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


def _attempt_holds(reserved: list[str], refuse: bool = False) -> AttemptHolds:
    def reserve(reservation_id: str, micros: int, _now: datetime) -> None:
        if refuse:
            raise ExecutionError(ExecutionCode.BUDGET_EXCEEDED)
        reserved.append(f"{reservation_id}={micros}")

    capped = Hold(1000, None, {"search:a": 1000}, cap_micros=1200)
    return AttemptHolds(capped, "rid", reserve, Grant("shared").admit)


def test_each_decision_takes_its_own_hold_and_is_renewed_with_the_call(monkeypatch: pytest.MonkeyPatch) -> None:
    reserved: list[str] = []
    holds = _attempt_holds(reserved)
    assert holds.decide(PRICE) and holds.decide(PRICE)  # held, not asked: neither counts toward the cap
    renewed: list[str] = []
    monkeypatch.setattr(attempt_holds, "renew", lambda _connection, one, _expires: renewed.append(one))

    attempt_holds.renew_holds(cast(Engine, SimpleNamespace(connect=contextlib.nullcontext)), holds)

    assert reserved == ["rid:decision:0=500", "rid:decision:1=500"]
    assert renewed == ["rid", "rid:decision:0", "rid:decision:1"]


def test_a_decision_the_ledger_refuses_is_not_kept() -> None:
    holds = _attempt_holds([], refuse=True)
    assert not holds.decide(PRICE) and holds.decisions == []


def test_an_asked_decision_counts_toward_the_per_call_cap() -> None:
    holds = _attempt_holds([])
    vendor_a = Attempt(tool="search", provider="a", request=None)  # type: ignore[arg-type]
    asked = holds.decide(PRICE)
    assert asked is not None and holds.could_run(vendor_a), "held but not asked yet: the vendor still fits"
    asked()
    assert not holds.could_run(vendor_a) and holds.decide(0.001) is None  # 500 asked + 1000 is past 1200
