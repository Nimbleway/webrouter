"""What ``web_run`` and the status tools say, by what the operator's router can do.

With no router ``web_run`` searches every prompt, and a router cannot pick research with no backend for it. Only a
router that can pick research gets the wording that asks for one thing per call and says the router picks the method;
any other server keeps the search wording, so an agent there still calls ``extract`` and ``research`` itself.
"""

from __future__ import annotations

from collections.abc import Collection
from typing import Any

from web_router.constants import (
    MCP_TOOL_BROWSE_STATUS,
    MCP_TOOL_DESCRIPTIONS,
    MCP_TOOL_PROPERTIES,
    MCP_TOOL_RESEARCH,
    MCP_TOOL_RESEARCH_STATUS,
)
from web_router.constants_mcp import (
    MCP_DESC_BROWSE_STATUS_ROUTED,
    MCP_DESC_RESEARCH_STATUS_ROUTED,
    MCP_DESC_WEB_RUN_ROUTED,
    MCP_TOOL_WEB_RUN,
    MCP_WEB_RUN_PROMPT_ROUTED,
)
from web_router.mcp import methods
from web_router.mcp.routing_config import McpRouting

ROUTED_DESCRIPTIONS: dict[str, str] = {
    MCP_TOOL_WEB_RUN: MCP_DESC_WEB_RUN_ROUTED,
    MCP_TOOL_RESEARCH_STATUS: MCP_DESC_RESEARCH_STATUS_ROUTED,
    MCP_TOOL_BROWSE_STATUS: MCP_DESC_BROWSE_STATUS_ROUTED,
}
"""The descriptions that replace :data:`~web_router.constants.MCP_TOOL_DESCRIPTIONS`' when :func:`routes` holds."""


def routes(routing: McpRouting) -> bool:
    """Whether ``web_run`` can do more than search: a router is set and research has a backend to run on."""
    return routing.router is not None and methods.usable(methods.METHODS[MCP_TOOL_RESEARCH])


def offered(routing: McpRouting, served: Collection[str]) -> bool:
    """Whether the server instructions should name ``web_run``: it is served, and :func:`routes` holds."""
    return MCP_TOOL_WEB_RUN in served and routes(routing)


def description(tool: str, routing: McpRouting) -> str:
    """The tool's description template, before its waits and limits are filled in."""
    return (routes(routing) and ROUTED_DESCRIPTIONS.get(tool)) or MCP_TOOL_DESCRIPTIONS[tool]


def properties(tool: str, routing: McpRouting) -> dict[str, Any]:
    """A copy of the tool's input properties, with ``web_run``'s ``prompt`` worded as :func:`description` is."""
    found: dict[str, Any] = dict(MCP_TOOL_PROPERTIES[tool])
    if tool == MCP_TOOL_WEB_RUN and routes(routing):
        found["prompt"] = {**found["prompt"], "description": MCP_WEB_RUN_PROMPT_ROUTED}
    return found
