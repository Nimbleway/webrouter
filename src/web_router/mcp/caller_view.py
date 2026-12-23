"""What a caller whose router was given its keys in code is shown: nothing read from the server's environment.

A router built with ``use_environment=False`` never uses the server's keys, so its tool list, capabilities
report and instructions are built with the environment unread: a backend only the server has a key for is not
offered, the report leaves out the sections that describe the server's variables, and the instructions name none
of them. Every tool is listed whatever keys the server holds, with every option it declares and every choice of each,
and every ``provider`` is a plain string: any backend that needs no key, or that the caller holds a key for
in ``provider_config``, can be named, and what it cannot serve is refused when called. The report does not name the
caller's own backends yet. A router that reads the environment -- the stdio server's -- is shown as before.
"""

from __future__ import annotations

from contextlib import AbstractContextManager
from typing import Any

from mcp_types import Tool

from web_router._environment import environment
from web_router.constants import MCP_ARG_PROVIDER, MCP_MSG_NO_BACKEND, MCP_TOOL_PROPERTIES
from web_router.constants_mcp_identity import MCP_MSG_CALLER_BACKENDS
from web_router.constants_search import MCP_ARG_MAX_AGE
from web_router.mcp.tools import WebRouterTools

SERVER_SECTIONS = ("env", "unlock", "raise_limits")
"""The capabilities report's sections that name the server's variables and where they came from."""


def as_read(tools: WebRouterTools) -> AbstractContextManager[None]:
    """The environment as ``tools``' router reads it: unread for a caller's, so errors for a caller name only the
    caller's own configuration."""
    return environment(tools.router.use_environment)


def listed_tools(tools: WebRouterTools) -> list[Tool]:
    """``tools``' list, built with the environment unread unless their router reads it."""
    with as_read(tools):
        listed = tools.list_tools()
    cached = tools.router.cache is not None
    return listed if tools.router.use_environment else [_for_caller(tool, cached) for tool in listed]


def _for_caller(tool: Tool, cached: bool) -> Tool:
    """A tool that takes a backend, with every option it declares and ``provider`` a plain string: the server cannot
    list the caller's keys, nor what their backends serve. ``max_age`` is there only where their router has a cache."""
    description = tool.description or ""
    properties = tool.input_schema["properties"]
    if MCP_ARG_PROVIDER not in properties and MCP_MSG_NO_BACKEND not in description:
        return tool
    declared = dict(MCP_TOOL_PROPERTIES.get(tool.name, {}))
    if not cached:
        declared.pop(MCP_ARG_MAX_AGE, None)
    return tool.model_copy(
        update={
            "description": description.split(MCP_MSG_NO_BACKEND)[0] + MCP_MSG_CALLER_BACKENDS,
            "input_schema": {
                **tool.input_schema,
                "properties": {**properties, **declared, MCP_ARG_PROVIDER: {"type": "string"}},
            },
        }
    )


def instructions(tools: WebRouterTools, *, remote: bool) -> str:
    """``tools``' instructions; for a router that does not read the environment, the same whatever keys the server
    holds, and naming none of its variables or files."""
    with as_read(tools):
        return tools.instructions(remote=remote, caller=not tools.router.use_environment)


def capabilities(tools: WebRouterTools) -> dict[str, Any]:
    """``tools``' capabilities report; for a router that does not read the environment, without its sections."""
    with as_read(tools):
        report = tools.capabilities()
    if tools.router.use_environment:
        return report
    return {name: value for name, value in report.items() if name not in SERVER_SECTIONS}
