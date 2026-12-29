"""``router_methods``: which methods each shipped router can pick, so MCP's ``web_run`` describes only those."""

from __future__ import annotations

from typing import Any

from tests.routing_plugin_helpers import NAME, PackagedEntry, installed_fixture  # noqa: F401  (fixture)
from web_router import RouteDecision, RouteRequest, register_router, unregister_router
from web_router.routing import registry
from web_router.routing import router_methods as methods
from web_router.routing.router_methods import is_shipped, router_methods

EVERY = {"search", "extract", "answer", "research", "browse"}


def test_every_shipped_router_says_which_methods_it_can_pick() -> None:
    assert set(methods._BUILTIN_METHODS) == set(registry._BUILTIN_ROUTERS) | set(methods._SHIPPED_PLUGINS)


def test_the_methods_follow_the_router_and_its_config() -> None:
    assert router_methods("optimize_for", None) == {"search"}
    assert router_methods("data-driven", None) == {"search", "extract", "research"}
    assert router_methods("data-driven", {"browse": True}) == {"search", "extract", "research", "browse"}
    chain = {"routers": ["optimize_for", {"name": "data-driven", "browse": True}]}
    assert router_methods("fallback", chain) == {"search", "extract", "research", "browse"}


def _route(req: RouteRequest) -> RouteDecision:
    return RouteDecision()


def test_a_router_that_is_not_built_in_may_pick_any_method() -> None:
    assert router_methods(_route, None) == EVERY
    register_router("optimize_for", lambda **config: _route)
    try:
        assert router_methods("optimize_for", None) == EVERY, "a registered name overrides the built-in"
    finally:
        unregister_router("optimize_for")


def test_a_name_two_packages_register_is_not_web_router_s_own(installed: list[Any]) -> None:
    installed.append(PackagedEntry(NAME, "tests.routing_plugin_helpers:Tiny", "tiny"))
    assert not is_shipped(NAME)
    installed.append(PackagedEntry(NAME, "tiny_fork:Tiny", "tiny-fork"))
    assert not is_shipped(NAME), "no package is named, so none matches web-router's own"
    assert router_methods(NAME, {}) == EVERY
