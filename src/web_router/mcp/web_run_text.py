"""Describe only the methods and job handles available through this MCP session."""

from __future__ import annotations

from collections.abc import Collection
from typing import Any

from web_router.constants import (
    MCP_TOOL_BROWSE,
    MCP_TOOL_BROWSE_STATUS,
    MCP_TOOL_DESCRIPTIONS,
    MCP_TOOL_EXTRACT,
    MCP_TOOL_PROPERTIES,
    MCP_TOOL_RESEARCH,
    MCP_TOOL_RESEARCH_STATUS,
    MCP_TOOL_SEARCH,
)
from web_router.constants_mcp import (
    MCP_DESC_BROWSE_STATUS_ROUTED,
    MCP_DESC_RESEARCH_STATUS_ROUTED,
    MCP_DESC_STATUS_ONLY,
    MCP_DESC_WEB_RUN,
    MCP_DESC_WEB_RUN_ROUTED,
    MCP_DESC_WEB_RUN_SEARCH_ONLY,
    MCP_DESC_WEB_RUN_UNAVAILABLE,
    MCP_TOOL_WEB_RUN,
    MCP_WEB_RUN_ASK_FACT,
    MCP_WEB_RUN_ASK_LIST,
    MCP_WEB_RUN_ASK_PAGE,
    MCP_WEB_RUN_BROWSE_BILL,
    MCP_WEB_RUN_EXTRACT,
    MCP_WEB_RUN_JOB,
    MCP_WEB_RUN_NO_EXTRACT,
    MCP_WEB_RUN_PROMPT_ROUTED,
    MCP_WEB_RUN_VERIFY,
)
from web_router.constants_mcp_context import MCP_TOOL_PARTNERS
from web_router.constants_mcp_hints import MCP_LOADED_FIRST, MCP_LOADED_FIRST_ROUTED, MCP_META_LOADED_FIRST
from web_router.constants_search import MCP_ARG_MAX_AGE
from web_router.mcp import methods
from web_router.mcp.routing_config import McpRouting
from web_router.routing.candidates import REQUEST_OF
from web_router.routing.router_methods import router_methods

_STATUS = {
    MCP_TOOL_RESEARCH_STATUS: (MCP_TOOL_RESEARCH, MCP_DESC_RESEARCH_STATUS_ROUTED),
    MCP_TOOL_BROWSE_STATUS: (MCP_TOOL_BROWSE, MCP_DESC_BROWSE_STATUS_ROUTED),
}


def eligible(routing: McpRouting, served: Collection[str]) -> tuple[str, ...]:
    """Which methods are served, have a backend and can be picked by the configured router."""
    if MCP_TOOL_WEB_RUN not in served:
        return ()
    possible = {MCP_TOOL_SEARCH} if routing.router is None else router_methods(routing.router, routing.router_config)
    return tuple(t for t in REQUEST_OF if t in possible and t in served and methods.usable(methods.METHODS[t]))


def chooses(routing: McpRouting, served: Collection[str]) -> bool:
    """Whether ``web_run`` chooses between methods here, so agents should send it each thing they need."""
    return routing.router is not None and len(eligible(routing, served)) > 1


def meta(tool: str, routing: McpRouting, served: Collection[str]) -> dict[str, bool] | None:
    """The tool's ``_meta``: those that do the web work here ask Claude Code to load them at the start.

    That is ``web_run`` where it chooses between methods or stands alone, and ``search`` and ``extract`` elsewhere.
    ``fetch_raw``, which reads the rest of a cut result, always asks.
    """
    routed = chooses(routing, served) or not {MCP_TOOL_SEARCH, MCP_TOOL_EXTRACT} & set(served)
    return MCP_META_LOADED_FIRST if tool in (MCP_LOADED_FIRST_ROUTED if routed else MCP_LOADED_FIRST) else None


def _asks(choices: Collection[str]) -> str:
    """What to ask ``web_run`` for, by what its methods can deliver."""
    kinds = [MCP_WEB_RUN_ASK_FACT]
    if MCP_TOOL_EXTRACT in choices or MCP_TOOL_BROWSE in choices:
        kinds.append(MCP_WEB_RUN_ASK_PAGE)
    if MCP_TOOL_RESEARCH in choices:
        kinds.append(MCP_WEB_RUN_ASK_LIST)
    return kinds[0] if len(kinds) == 1 else ", ".join(kinds[:-1]) + " or " + kinds[-1]


def description(tool: str, routing: McpRouting, served: Collection[str]) -> str:
    """The tool's description before the server fills in wait times."""
    if tool in _STATUS:
        starter, routed = _STATUS[tool]
        if starter not in served:
            return MCP_DESC_STATUS_ONLY.replace("{method}", starter)
        if routing.router is not None and starter in eligible(routing, served):
            return routed
    if tool != MCP_TOOL_WEB_RUN:
        return MCP_TOOL_DESCRIPTIONS[tool]
    choices = eligible(routing, served)
    if not choices:
        return MCP_DESC_WEB_RUN_UNAVAILABLE
    if routing.router is None:
        return MCP_DESC_WEB_RUN
    if choices == (MCP_TOOL_SEARCH,):
        return MCP_DESC_WEB_RUN_SEARCH_ONLY
    return _routed(choices, served)


def _routed(choices: tuple[str, ...], served: Collection[str]) -> str:
    """``web_run``'s description for a router that chooses between ``choices``."""
    text = MCP_DESC_WEB_RUN_ROUTED.format(asks=_asks(choices), methods=", ".join(choices))
    for method in (MCP_TOOL_RESEARCH, MCP_TOOL_BROWSE):
        if method in choices:
            text += MCP_WEB_RUN_JOB.format(method=method.capitalize(), status=MCP_TOOL_PARTNERS[method])
    if MCP_TOOL_BROWSE in choices:
        text += MCP_WEB_RUN_BROWSE_BILL
    if MCP_TOOL_RESEARCH in choices:
        text += MCP_WEB_RUN_VERIFY + (MCP_WEB_RUN_EXTRACT if MCP_TOOL_EXTRACT in served else MCP_WEB_RUN_NO_EXTRACT)
    return text


def declared(tool: str, *, cached: bool) -> dict[str, Any]:
    """A copy of the options ``tool`` declares; ``max_age`` only where the router has a cache."""
    found: dict[str, Any] = dict(MCP_TOOL_PROPERTIES.get(tool, {}))
    if not cached:
        found.pop(MCP_ARG_MAX_AGE, None)  # a model offered max_age with no cache would trust a freshness never kept
    return found


def properties(tool: str, routing: McpRouting, *, cached: bool = False) -> dict[str, Any]:
    """The input properties with a prompt appropriate to a routed call."""
    found = declared(tool, cached=cached)
    if tool == MCP_TOOL_WEB_RUN and routing.router is not None:
        found["prompt"] = {**found["prompt"], "description": MCP_WEB_RUN_PROMPT_ROUTED}
    return found
