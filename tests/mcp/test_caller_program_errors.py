"""Errors for a caller name only the caller's own configuration, when a program a backend runs is missing."""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

import pytest

from web_router._environment import environment
from web_router.client import AsyncWebRouter
from web_router.constants import (
    ENV_LOCAL_BROWSER_PATH,
    ENV_OBSCURA_PATH,
    MCP_ARG_PROVIDER,
    MCP_TOOL_BROWSER_OPEN,
    MCP_TOOL_EXTRACT,
)
from web_router.constants_lightpanda import ENV_LIGHTPANDA_PATH
from web_router.constants_mcp_context import ENV_MCP_TOOLS, MCP_MSG_PLAN_NOT_SERVED
from web_router.mcp.identity import LOCAL, Principal
from web_router.mcp.messages import error_text
from web_router.mcp.server import call_tool
from web_router.mcp.tools import WebRouterTools
from web_router.providers import _local_find

CALLS: list[tuple[str, str, dict[str, Any], str, str]] = [
    (MCP_TOOL_BROWSER_OPEN, "local", {}, ENV_LOCAL_BROWSER_PATH, "found no Chromium-family browser"),
    (MCP_TOOL_BROWSER_OPEN, "lightpanda", {}, ENV_LIGHTPANDA_PATH, "no `lightpanda` binary found"),
    (MCP_TOOL_EXTRACT, "obscura", {"urls": ["https://example.com"]}, ENV_OBSCURA_PATH, "no `obscura` binary found"),
]
CALLER = Principal("caller", frozenset({MCP_TOOL_BROWSER_OPEN, MCP_TOOL_EXTRACT}))
VARIABLE = r"\b[A-Z][A-Z0-9]*_[A-Z0-9_]+\b"
IDS = [provider for _, provider, *_ in CALLS]


@pytest.fixture(autouse=True)
def no_program(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No program on ``PATH`` or where ``local`` looks for one."""
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(_local_find, "_candidates", lambda: [])
    monkeypatch.setenv(ENV_MCP_TOOLS, ",".join(CALLER.tools or ()))
    for _, _, _, variable, _ in CALLS:
        monkeypatch.delenv(variable, raising=False)


async def _shown(tools: WebRouterTools, call: tuple[str, str, dict[str, Any], str, str], who: Principal) -> str:
    tool, provider, arguments, _, _ = call
    result = await call_tool(tools, tool, {**arguments, MCP_ARG_PROVIDER: provider}, who)
    assert result.is_error
    return "".join(getattr(part, "text", "") for part in result.content)


@pytest.mark.parametrize("call", CALLS, ids=IDS)
async def test_a_callers_missing_program_names_only_their_own_configuration(
    call: tuple[str, str, dict[str, Any], str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(call[3], sys.executable)  # the server's own setting, which a caller's router ignores
    shown = await _shown(WebRouterTools(AsyncWebRouter(use_environment=False)), call, CALLER)

    assert call[4] in shown, shown
    assert not re.search(VARIABLE, shown) and "provider_config" not in shown, shown


@pytest.mark.parametrize("call", CALLS, ids=IDS)
async def test_a_stdio_servers_missing_program_still_names_its_variable(
    call: tuple[str, str, dict[str, Any], str, str],
) -> None:
    shown = await _shown(WebRouterTools(), call, LOCAL)

    assert call[4] in shown and call[3] in shown, shown


def test_a_variable_that_is_not_a_programs_path_is_left_for_a_caller() -> None:
    with environment(False):
        blocked = MCP_MSG_PLAN_NOT_SERVED.format(tool="search", env_var=ENV_MCP_TOOLS)
        shown = error_text(ValueError(blocked))

    assert shown == blocked
