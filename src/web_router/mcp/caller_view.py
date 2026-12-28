"""What a caller whose router was given its keys in code is shown: nothing read from the server's environment.

A router built with ``use_environment=False`` never uses the server's keys, so its tool list, capabilities
report and instructions are built with the environment unread: a backend only the server has a key for is not
offered, the report leaves out the sections that describe the server's variables, and the instructions name none
of them. Every tool is listed whatever keys the server holds, with every option it declares and every choice of each,
and every ``vendor`` is a plain string: any backend that needs no key, or that the caller holds a key for
in ``provider_config``, can be named, and what it cannot serve is refused when called. The report lists, per method,
the backends the caller's own ``provider_config`` lets it build, beside the keyless ones. A router that reads the
environment -- the stdio server's -- is shown as before.
"""

from __future__ import annotations

from contextlib import AbstractContextManager
from typing import Any

from mcp_types import Tool

from web_router._environment import environment
from web_router.constants import (
    AUTO_SETTING_PROVIDERS,
    MCP_METHOD_BROWSER,
    MCP_MSG_NO_BACKEND,
    PROVIDER_AUTO,
)
from web_router.constants_candidates import AUTO_GETTERS
from web_router.constants_live_data import MCP_METHOD_LIVE_DATA
from web_router.constants_mcp_args import MCP_ARG_VENDOR
from web_router.constants_mcp_identity import MCP_MSG_CALLER_BACKENDS
from web_router.live_data_backends import _keyed_in_code
from web_router.mcp.methods import EACH_METHOD, METHODS
from web_router.mcp.tools import WebRouterTools
from web_router.mcp.web_run_text import declared
from web_router.providers._chain import _configured_in

SERVER_SECTIONS = ("env", "unlock", "raise_limits")
"""The capabilities report's sections that name the server's variables and where they came from."""

GETTERS = {**AUTO_GETTERS, MCP_METHOD_LIVE_DATA: "get_live_data_provider", MCP_METHOD_BROWSER: "get_browser_provider"}
"""Per method, the router method that builds a named backend, and caches it on the router that closes it."""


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
    """A tool that takes a backend, with every option it declares and ``vendor`` a plain string: the server cannot
    list the caller's keys, nor what their backends serve. ``max_age`` is there only where their router has a cache."""
    description = tool.description or ""
    properties = tool.input_schema["properties"]
    # The data API tools have a ``vendor`` of their own, a catalog's slug: only a method's tool takes a backend.
    if tool.name not in METHODS:
        return tool
    return tool.model_copy(
        update={
            "description": description.split(MCP_MSG_NO_BACKEND)[0] + MCP_MSG_CALLER_BACKENDS,
            "input_schema": {
                **tool.input_schema,
                "properties": {**properties, **declared(tool.name, cached=cached), MCP_ARG_VENDOR: {"type": "string"}},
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

    A backend handed a key, a client or a setting, by the rule automatic routing uses, is listed only when the
    router builds it from that entry, so a named call to it works; a key under ``auto``'s ``members_config`` reaches
    ``auto`` alone, so it is not listed. ``auto`` is listed beside a key, but never for live data, which has none.
    """
    router = tools.router
    in_code = _configured_in(router._config) - {PROVIDER_AUTO}
    listed: dict[str, list[str]] = {}
    for method in EACH_METHOD:
        live = method.key == MCP_METHOD_LIVE_DATA
        named = {name for name in method.env if name in in_code or (live and _keyed_in_code(router, name))}
        if held := {name for name in named if _builds(tools, method.key, name)}:
            listed[method.key] = sorted({*report[method.key], *held, *(() if live else (PROVIDER_AUTO,))})
    return listed


def _builds(tools: WebRouterTools, method: str, name: str) -> bool:
    """Whether the caller's router builds backend ``name`` for ``method``: no network call, and never a server key.

    An entry the backend refuses is not listed, whatever it raises. A backend that checks its setting on the first
    call, not when built, needs that setting in its entry too.
    """
    setting = AUTO_SETTING_PROVIDERS.get(name)
    if setting and not tools.router._config_for(name).get(setting):
        return False
    try:
        getattr(tools.router, GETTERS[method])(name)
    except Exception:  # an entry its backend refuses, however it refuses it, fails a named call too
        return False
    return True
