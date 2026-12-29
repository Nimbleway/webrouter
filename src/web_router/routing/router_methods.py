"""Which methods each router web-router ships can pick for its config, so MCP's ``web_run`` describes only those."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, get_args

from web_router.constants_data_driven import DATA_DRIVEN_DIST, DATA_DRIVEN_ROUTER_NAME
from web_router.constants_decider import LLM_ROUTER_NAME, SYSTEMONE_ROUTER_NAME
from web_router.constants_decider_gemini import GEMINI_ROUTER_NAME
from web_router.constants_fallback import FALLBACK_NAME_KEY, FALLBACK_ROUTER_NAME
from web_router.constants_prefer import OPTIMIZE_FOR_ROUTER_NAME, PREFERRED_ROUTER_NAME
from web_router.constants_remote import REMOTE_ROUTER_NAME
from web_router.constants_routing import CHEAPEST_ROUTER_NAME, RULES_ROUTER_NAME
from web_router.routing.contract import ToolName
from web_router.routing.plugins import plugin_dist
from web_router.routing.registry import is_builtin, is_plugin

_EVERY_METHOD: frozenset[ToolName] = frozenset(get_args(ToolName))

_SHIPPED_PLUGINS = {DATA_DRIVEN_ROUTER_NAME: DATA_DRIVEN_DIST}
"""Router name -> the package web-router depends on for it: its own router, though served by entry point."""


def is_shipped(name: str) -> bool:
    """Whether ``name`` builds a router web-router ships: a built-in one, or one from a package it depends on."""
    dist = _SHIPPED_PLUGINS.get(name)
    return is_builtin(name) or (dist is not None and is_plugin(name) and plugin_dist(name) == dist)


def _data_driven_methods(config: Mapping[str, Any]) -> frozenset[ToolName]:
    """Every method but answer; browse only when its config turns browse on."""
    left_out: set[ToolName] = {"answer"} if config.get("browse") else {"answer", "browse"}
    return _EVERY_METHOD - left_out


def _fallback_methods(config: Mapping[str, Any]) -> frozenset[ToolName]:
    """What any member can pick, and search, which a plan runs when no member decides."""
    found: set[ToolName] = {"search"}
    for member in config.get("routers") or ():
        if isinstance(member, Mapping):  # a name beside that router's own config, as the chain builds it
            own = {key: value for key, value in member.items() if key != FALLBACK_NAME_KEY}
            found |= router_methods(member.get(FALLBACK_NAME_KEY), own)
        else:
            found |= router_methods(member, None)
    return frozenset(found)


_BUILTIN_METHODS: dict[str, Callable[[Mapping[str, Any]], frozenset[ToolName]]] = {
    RULES_ROUTER_NAME: lambda config: frozenset({"search", "extract", "research"}),
    DATA_DRIVEN_ROUTER_NAME: _data_driven_methods,
    REMOTE_ROUTER_NAME: lambda config: _EVERY_METHOD,
    LLM_ROUTER_NAME: lambda config: _EVERY_METHOD,
    SYSTEMONE_ROUTER_NAME: lambda config: _EVERY_METHOD,
    GEMINI_ROUTER_NAME: lambda config: _EVERY_METHOD,
    FALLBACK_ROUTER_NAME: _fallback_methods,
    CHEAPEST_ROUTER_NAME: lambda config: frozenset({"search"}),
    OPTIMIZE_FOR_ROUTER_NAME: lambda config: frozenset({"search"}),
    PREFERRED_ROUTER_NAME: lambda config: frozenset({"search"}),
}
"""Shipped name -> the methods that router can pick for its config; every router :func:`is_shipped` names has one."""


def router_methods(router: object, config: Mapping[str, Any] | None) -> frozenset[ToolName]:
    """The methods ``router`` can pick: known for a shipped router's name, every method for any other router."""
    if not isinstance(router, str) or not is_shipped(router):
        return _EVERY_METHOD
    return _BUILTIN_METHODS[router](config or {})
