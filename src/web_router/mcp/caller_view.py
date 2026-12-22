"""What a caller whose router was given its keys in code is shown: nothing read from the server's environment.

A router built with ``use_environment=False`` never uses the server's keys, so its tool list and capabilities
report are built with the environment unread: a backend only the server has a key for is not offered, and the
report leaves out the sections that describe the server's variables. Every tool is listed whatever keys the
server holds, and one no keyless backend serves says it runs on the caller's own keys. Backends the caller
holds a key for in ``provider_config`` are not named yet, but naming one works, and so does automatic routing
over them: only what is listed changes. A router that reads the environment -- the stdio server's -- is shown as before.
"""

from __future__ import annotations

from typing import Any

from mcp_types import Tool

from web_router._environment import environment
from web_router.constants import MCP_ARG_PROVIDER, MCP_MSG_NO_BACKEND
from web_router.constants_mcp_identity import MCP_MSG_CALLER_BACKENDS
from web_router.mcp.tools import WebRouterTools

SERVER_SECTIONS = ("env", "unlock", "raise_limits")
"""The capabilities report's sections that name the server's variables and where they came from."""


def listed_tools(tools: WebRouterTools) -> list[Tool]:
    """``tools``' list, built with the environment unread unless their router reads it."""
    with environment(tools.router.use_environment):
        listed = tools.list_tools()
    return listed if tools.router.use_environment else [_for_caller(tool) for tool in listed]


def _for_caller(tool: Tool) -> Tool:
    """A tool no keyless backend serves, told as running on the caller's own keys: never as having none."""
    description = tool.description or ""
    if MCP_MSG_NO_BACKEND not in description:
        return tool
    properties = {MCP_ARG_PROVIDER: {"type": "string"}, **tool.input_schema["properties"]}
    return tool.model_copy(
        update={
            "description": description.split(MCP_MSG_NO_BACKEND)[0] + MCP_MSG_CALLER_BACKENDS,
            "input_schema": {**tool.input_schema, "properties": properties},
        }
    )


def capabilities(tools: WebRouterTools) -> dict[str, Any]:
    """``tools``' capabilities report; for a router that does not read the environment, without its sections."""
    with environment(tools.router.use_environment):
        report = tools.capabilities()
    if tools.router.use_environment:
        return report
    return {name: value for name, value in report.items() if name not in SERVER_SECTIONS}
