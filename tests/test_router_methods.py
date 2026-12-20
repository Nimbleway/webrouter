"""``router_methods``: which methods each shipped router can pick, so MCP's ``web_run`` describes only those."""

from __future__ import annotations

from web_router import RouteDecision, RouteRequest, register_router, unregister_router
from web_router.routing import registry
from web_router.routing import router_methods as methods
from web_router.routing.router_methods import router_methods

EVERY = {"search", "extract", "answer", "research", "browse"}


def test_every_shipped_router_says_which_methods_it_can_pick() -> None:
    assert set(methods._BUILTIN_METHODS) == set(registry._BUILTIN_ROUTERS) | set(methods._SHIPPED_PLUGINS)


def test_the_methods_follow_the_router_and_its_config() -> None:
    assert router_methods("preferred", None) == {"search"}
    assert router_methods("data-driven", None) == {"search", "extract", "research"}
    assert router_methods("data-driven", {"browse": True}) == {"search", "extract", "research", "browse"}
    chain = {"routers": ["preferred", {"name": "data-driven", "browse": True}]}
    assert router_methods("fallback", chain) == {"search", "extract", "research", "browse"}


def _route(req: RouteRequest) -> RouteDecision:
    return RouteDecision()


def test_a_router_that_is_not_built_in_may_pick_any_method() -> None:
    assert router_methods(_route, None) == EVERY
    register_router("preferred", lambda **config: _route)
    try:
        assert router_methods("preferred", None) == EVERY, "a registered name overrides the built-in"
    finally:
        unregister_router("preferred")
