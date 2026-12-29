"""In a ``fallback``, each priced member is held on its own: one the budget refuses is passed over, never asked.

``vendor-a`` costs 0.001, held first, so a 0.0012 day budget leaves 0.0002 for decisions.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any

import pytest
from tests.candidates_helpers import Shown
from tests.gateway.execution.conftest import KEYS, SET, TEAM, WIDE, Rig, config, new_id, search
from tests.gateway.execution.test_paid_decisions import _decided
from tests.gateway.isolation.accounts import config as router_config
from tests.gateway.isolation.gateway_adapter import GatewayPool

from web_router import AsyncWebRouter, RouteDecision
from web_router.routing.registry import register_router, unregister_router
from web_router_gateway.config.routers import router_arguments

PRICES = {"dear-decider": 0.0005, "cheap-decider": 0.0001}
"""The fallback's members in order: the first costs more than the budget leaves, the second fits."""


@pytest.fixture
def deciders(rig: Rig) -> Iterator[dict[str, Shown]]:
    shown = {name: Shown(RouteDecision(attempts=["search:vendor-a"]), timeout_s=5.0) for name in PRICES}
    for name, router in shown.items():
        register_router(name, lambda router=router: router)
    members: list[Any] = [{"name": name, "decision_cost_usd": price} for name, price in PRICES.items()]

    def routed(backend_keys: Mapping[str, str]) -> AsyncWebRouter:
        priced = router_arguments("fallback", {"routers": members}, None)
        return AsyncWebRouter(provider_config=router_config(backend_keys), use_environment=False, **priced)

    rig.pool.close()
    rig.pool = GatewayPool({SET: KEYS}, routed).pool
    yield shown
    for name in PRICES:
        unregister_router(name)


def _budget(limit_usd: float) -> Any:
    return config(teams=[{"id": TEAM, "budgets": [{"limit_usd": limit_usd, "period": "day"}]}])


async def test_a_member_the_budget_refuses_is_passed_over_and_the_next_one_held_and_asked(
    rig: Rig, deciders: dict[str, Shown]
) -> None:
    request_id = new_id()
    done = await rig.executor(_budget(0.0012)).run(WIDE, search("call"), request_id=request_id)

    assert not deciders["dear-decider"].reqs and len(deciders["cheap-decider"].reqs) == 1
    assert done.response.provider == "vendor-a" and done.charged_micros == 100  # the vendor answered free
    assert done.response.decision.router == "fallback(dear-decider, cheap-decider)"  # named as their inner routers
    assert _decided(rig) == [(f"{request_id}:decision:1", 100)]  # decision:0 was the first member's, refused


async def test_when_no_member_can_be_held_none_is_asked_and_the_call_runs_on_auto(
    rig: Rig, deciders: dict[str, Shown]
) -> None:
    done = await rig.executor(_budget(0.00105)).run(WIDE, search("call"), request_id=new_id())

    assert not any(shown.reqs for shown in deciders.values())
    assert done.response.provider == "vendor-a" and done.charged_micros == 0 and not _decided(rig)
