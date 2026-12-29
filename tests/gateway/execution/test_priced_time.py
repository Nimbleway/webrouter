"""Writing a priced decision's hold does not use up its decider's own time limit."""

from __future__ import annotations

import time
from collections.abc import Mapping
from typing import Any

import pytest
from tests.candidates_helpers import Shown
from tests.gateway.execution.conftest import KEYS, SET, WIDE, Rig, new_id, search
from tests.gateway.isolation.accounts import config as router_config
from tests.gateway.isolation.gateway_adapter import GatewayPool

from web_router import AsyncWebRouter, RouteDecision, RouteRequest
from web_router.routing.registry import register_router, unregister_router
from web_router_gateway.config.routers import router_arguments
from web_router_gateway.execution.attempt_holds import AttemptHolds


class Slow(Shown):
    """A decider that takes 0.1 s of its 0.2 s limit to answer."""

    def route(self, req: RouteRequest) -> RouteDecision:
        time.sleep(0.1)
        return super().route(req)


async def test_a_slow_hold_leaves_the_decider_its_own_time(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    held = AttemptHolds.decide
    monkeypatch.setattr(AttemptHolds, "decide", lambda self, price: (time.sleep(0.15), held(self, price))[1])
    decider = Slow(RouteDecision(attempts=["search:vendor-b"]), timeout_s=0.2)
    register_router("slow-decider", lambda: decider)

    def routed(backend_keys: Mapping[str, str]) -> AsyncWebRouter:
        priced: Any = router_arguments("slow-decider", {"decision_cost_usd": 0.0005}, None)
        return AsyncWebRouter(provider_config=router_config(backend_keys), use_environment=False, **priced)

    rig.pool.close()
    rig.pool = GatewayPool({SET: KEYS}, routed).pool
    try:
        done = await rig.executor().run(WIDE, search("call"), request_id=new_id())
    finally:
        unregister_router("slow-decider")
    assert done.response.provider == "vendor-b" and done.charged_micros == 500  # the decider's pick, not auto's
