"""A network router with a price above zero is built inside the Gateway's priced router; a free one is built as is."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterator
from typing import Any

import pytest

from tests.candidates_helpers import Shown
from tests.gateway.providers.test_profiles import REMOTE, SECRET, URL, _config, _fallback
from web_router import RouteDecision
from web_router.routing.contract import RouteRequest
from web_router.routing.registry import register_router, unregister_router
from web_router_gateway.config.routers import router_arguments
from web_router_gateway.providers.profiles import profile_refusal
from web_router_gateway.routing import PRICED_ROUTER, Priced
from web_router_gateway.routing.priced import Decide, DecisionNotHeldError, _priced, deciding


@pytest.fixture(autouse=True)
def plugin() -> Iterator[None]:
    register_router("acme-plugin", object)
    yield
    unregister_router("acme-plugin")


def test_a_priced_network_router_is_wrapped_with_its_key_and_price() -> None:
    built = router_arguments("llm", {"decision_cost_usd": 0.01, "model": "m"}, "k")
    inner = {"inner": "llm", "inner_config": {"model": "m", "api_key": "k"}, "decision_cost_usd": 0.01}
    assert built == {"router": PRICED_ROUTER, "router_config": inner}


@pytest.mark.parametrize(("router", "price"), [("llm", 0), ("preferred", 0.01), ("fallback", 0.01)])
def test_a_free_or_local_router_is_built_as_is(router: str, price: float) -> None:
    assert router_arguments(router, {"decision_cost_usd": price}, None)["router"] == router


def test_a_priced_fallback_member_is_wrapped_and_a_free_one_is_not() -> None:
    members = [
        {"name": "remote", "url": URL, "decision_cost_usd": 0.002},
        {"name": "acme-plugin", "decision_cost_usd": 0},
    ]
    built = router_arguments("fallback", {"routers": members}, "k")["router_config"]["routers"]
    remote = {"name": PRICED_ROUTER, "inner": "remote", "inner_config": {"url": URL, "api_key": "k"}}
    assert built == [remote | {"decision_cost_usd": 0.002}, {"name": "acme-plugin"}]


@pytest.mark.parametrize(
    "profile",
    [
        REMOTE | {"options": {"url": URL, "decision_cost_usd": 0.002}},
        {"router": "acme-plugin", "options": {"decision_cost_usd": 1}},
        _fallback("rules", {"name": "remote", "url": URL, "decision_cost_usd": 0.002}) | {"secret": SECRET},
    ],
)
def test_with_the_switch_on_a_priced_decider_loads_and_runs(profile: dict[str, Any]) -> None:
    assert profile_refusal(_config(profile, external=True), "p") is None


async def test_the_priced_router_shows_its_inner_routers_time_limit_and_closes_it() -> None:
    closed: list[str] = []

    async def aclose(_self: object) -> None:
        closed.append("aclose")

    inner = type("Inner", (), {"timeout_s": 2.0, "close": lambda _self: closed.append("close"), "aclose": aclose})()
    register_router("closing", lambda: inner)
    try:
        priced = _priced(inner="closing", decision_cost_usd=0.5)
        assert isinstance(priced, Priced) and priced.timeout_s == 2.5  # and half a second to write its hold
        priced.close()
        await priced.aclose()
    finally:
        unregister_router("closing")
    assert closed == ["close", "aclose"]


def _slow_hold(marked: list[str], seconds: float = 0.15) -> Decide:
    """A decision hold that takes ``seconds`` to write, and records the decision marked asked."""

    def decide(_price: float) -> Any:
        time.sleep(seconds)
        return lambda: marked.append("asked")

    return decide


def _request(deadline_s: float) -> RouteRequest:
    return RouteRequest(prompt="q", candidates=(), deadline_s=deadline_s)


@pytest.mark.parametrize(("deadline_s", "given"), [(0.7, 0.2), (0.25, 0.1)], ids=["own limit", "time left"])
async def test_the_decider_keeps_its_own_time_limit_while_its_hold_is_written(deadline_s: float, given: float) -> None:
    shown, marked = Shown(RouteDecision(attempts=["search:vendor-b"]), timeout_s=0.2), list[str]()
    priced = Priced(shown, 0.5)
    with deciding(_slow_hold(marked)):
        await priced.aroute(_request(deadline_s))
    assert priced.timeout_s == pytest.approx(0.7) and marked == ["asked"]
    assert shown.reqs[0].deadline_s == pytest.approx(given, abs=0.05)


async def test_a_hold_that_uses_up_the_routers_time_leaves_the_decision_unasked_and_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    shown, marked = Shown(), list[str]()
    with deciding(_slow_hold(marked, 0.05)), pytest.raises(DecisionNotHeldError):
        await Priced(shown, 0.5).aroute(_request(0.01))
    assert not marked and not shown.reqs and "writing its hold took the router's time" in caplog.text


@pytest.mark.parametrize(("own", "named"), [(None, "acme"), ("acme v2", "acme v2")])
def test_a_priced_router_is_named_as_its_inner_router(own: str | None, named: str) -> None:
    assert Priced(Shown(router_name=own), 0.5, "acme").router_name == named


@pytest.mark.parametrize("blocking", ["hold", "decider"])
async def test_neither_the_hold_nor_a_plain_decider_blocks_the_event_loop(blocking: str) -> None:
    ticks: list[float] = []

    async def tick() -> None:
        while True:
            ticks.append(time.perf_counter())
            await asyncio.sleep(0.01)

    class Slow(Shown):
        def route(self, req: RouteRequest) -> RouteDecision:
            time.sleep(0.15 if blocking == "decider" else 0)
            return super().route(req)

    ticking = asyncio.create_task(tick())
    with deciding(_slow_hold([], 0.15 if blocking == "hold" else 0)):
        await Priced(Slow(timeout_s=1.0), 0.5).aroute(_request(2.0))
    ticking.cancel()
    assert len(ticks) >= 5  # the loop kept running while the hold or the decider blocked its thread
