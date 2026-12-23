"""What a caller whose router was given its keys in code is shown: nothing read from the server's environment.

A router built with ``use_environment=False`` never uses the server's keys, so its tool list, capabilities
report and instructions are built with the environment unread: a backend only the server has a key for is not
offered, the report leaves out the sections that describe the server's variables, and the instructions name none
of them. Every tool is listed whatever keys the server holds, with every option it declares and every choice of each,
and every ``provider`` is a plain string: any backend that needs no key, or that the caller holds a key for
in ``provider_config``, can be named, and what it cannot serve is refused when called. The report lists, per method,
the backends the caller's own ``provider_config`` holds a key for, beside the keyless ones. A router that reads the
environment -- the stdio server's -- is shown as before.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import AbstractContextManager
from typing import Any

from mcp_types import Tool

from web_router._environment import environment
from web_router.constants import (
    ENV_OXYLABS_USERNAME,
    MCP_ARG_PROVIDER,
    MCP_MSG_NO_BACKEND,
    MCP_TOOL_EXTRACT,
    MCP_TOOL_PROPERTIES,
    PROVIDER_AUTO,
    PROVIDER_OXYLABS,
)
from web_router.constants_litellm import ENV_LITELLM_PROXY_API_BASE
from web_router.constants_live_data import MCP_METHOD_LIVE_DATA
from web_router.constants_mcp_identity import MCP_MSG_CALLER_BACKENDS
from web_router.live_data_backends import _keyed_in_code
from web_router.mcp.methods import EACH_METHOD, Method
from web_router.mcp.tools import WebRouterTools
from web_router.providers._chain import _configured_in

SERVER_SECTIONS = ("env", "unlock", "raise_limits")
"""The capabilities report's sections that name the server's variables and where they came from."""

SETTING_FIELDS = {ENV_OXYLABS_USERNAME: "username", ENV_LITELLM_PROXY_API_BASE: "base_url"}
"""The ``provider_config`` field holding each setting a search backend needs beside its key, by its variable."""


def as_read(tools: WebRouterTools) -> AbstractContextManager[None]:
    """The environment as ``tools``' router reads it: unread for a caller's, so errors for a caller name only the
    caller's own configuration."""
    return environment(tools.router.use_environment)


def listed_tools(tools: WebRouterTools) -> list[Tool]:
    """``tools``' list, built with the environment unread unless their router reads it."""
    with as_read(tools):
        listed = tools.list_tools()
    return listed if tools.router.use_environment else [_for_caller(tool) for tool in listed]


def _for_caller(tool: Tool) -> Tool:
    """A tool that takes a backend, with every option it declares and ``provider`` a plain string: the server cannot
    list the caller's keys, nor what their backends serve."""
    description = tool.description or ""
    properties = tool.input_schema["properties"]
    if MCP_ARG_PROVIDER not in properties and MCP_MSG_NO_BACKEND not in description:
        return tool
    declared = MCP_TOOL_PROPERTIES.get(tool.name, {})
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
    shown = {name: value for name, value in report.items() if name not in SERVER_SECTIONS}
    return {**shown, **_own_backends(tools, shown)}


def _own_backends(tools: WebRouterTools, report: dict[str, Any]) -> dict[str, list[str]]:
    """Each method a backend's own ``provider_config`` entry unlocks, with those backends added to ``report``'s.

    A key counts as automatic routing counts it, and only with the setting the backend also needs, as for a key in
    the environment; a key under ``auto``'s ``members_config`` reaches ``auto`` alone, so it is not listed. ``auto`` is
    listed beside a key, but never for live data, which has none.
    """
    config = tools.router._config
    in_code = _configured_in(config) - {PROVIDER_AUTO}
    listed: dict[str, list[str]] = {}
    for method in EACH_METHOD:
        live = method.key == MCP_METHOD_LIVE_DATA
        held = (
            {name for name in method.env if _keyed_in_code(tools.router, name)}
            if live
            else {name for name in in_code & method.env.keys() if _with_settings(method, name, config.get(name, {}))}
        )
        if held:
            listed[method.key] = sorted({*report[method.key], *held, *(() if live else (PROVIDER_AUTO,))})
    return listed


def _with_settings(method: Method, name: str, config: Mapping[str, Any]) -> bool:
    """Whether ``config`` holds what ``name`` needs beside its key for ``method``: Oxylabs' username, which its Web API
    key replaces for extract, and a LiteLLM proxy's URL."""
    if name == PROVIDER_OXYLABS and method.key == MCP_TOOL_EXTRACT:
        return bool(config.get("username") or config.get("web_api_key"))
    return all(config.get(SETTING_FIELDS[setting]) for setting in method.settings.get(name, ()))
