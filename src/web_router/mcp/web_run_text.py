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
    MCP_WEB_RUN_READ,
    MCP_WEB_RUN_VERIFY,
)
from web_router.constants_mcp_context import MCP_ROUTED_UNLISTED_TOOLS, MCP_TOOL_PARTNERS
from web_router.mcp import allowlist, methods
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


def unlisted(routing: McpRouting, served: Collection[str]) -> frozenset[str]:
    """The slim profile's tools ``web_run`` stands in for: served, and planned by the router, but not listed."""
    return MCP_ROUTED_UNLISTED_TOOLS if allowlist.slim() and chooses(routing, served) else frozenset()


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
    return _routed(choices, served, unlisted(routing, served))


def _routed(choices: tuple[str, ...], served: Collection[str], hidden: Collection[str]) -> str:
    """``web_run``'s description for a router that chooses between ``choices``."""
    text = MCP_DESC_WEB_RUN_ROUTED.format(asks=_asks(choices), methods=", ".join(choices))
    for method in (MCP_TOOL_RESEARCH, MCP_TOOL_BROWSE):
        if method in choices:
            text += MCP_WEB_RUN_JOB.format(method=method.capitalize(), status=MCP_TOOL_PARTNERS[method])
    if MCP_TOOL_BROWSE in choices:
        text += MCP_WEB_RUN_BROWSE_BILL
    if MCP_TOOL_RESEARCH in choices:
        text += MCP_WEB_RUN_VERIFY + _reader(choices, served, hidden)
    return text


def _reader(choices: Collection[str], served: Collection[str], hidden: Collection[str]) -> str:
    """Which listed tool reads the pages a research report cites."""
    if MCP_TOOL_EXTRACT in hidden and MCP_TOOL_EXTRACT in choices:
        return MCP_WEB_RUN_READ
    return MCP_WEB_RUN_EXTRACT if MCP_TOOL_EXTRACT in served else MCP_WEB_RUN_NO_EXTRACT


def properties(tool: str, routing: McpRouting) -> dict[str, Any]:
    """The input properties with a prompt appropriate to a routed call."""
    found: dict[str, Any] = dict(MCP_TOOL_PROPERTIES[tool])
    if tool == MCP_TOOL_WEB_RUN and routing.router is not None:
        found["prompt"] = {**found["prompt"], "description": MCP_WEB_RUN_PROMPT_ROUTED}
    return found
