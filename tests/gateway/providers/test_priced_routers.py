"""A network router with a price above zero is built inside the Gateway's priced router; a free one is built as is."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from tests.gateway.providers.test_profiles import REMOTE, SECRET, URL, _config, _fallback
from web_router.routing.registry import register_router, unregister_router
from web_router_gateway.config.routers import router_arguments
from web_router_gateway.providers.profiles import profile_refusal
from web_router_gateway.routing import PRICED_ROUTER, Priced
from web_router_gateway.routing.priced import _priced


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
        assert isinstance(priced, Priced) and priced.timeout_s == 2.0
        priced.close()
        await priced.aclose()
    finally:
        unregister_router("closing")
    assert closed == ["close", "aclose"]
