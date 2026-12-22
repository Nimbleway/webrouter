"""Errors for a caller name only the caller's own configuration; a stdio server's still name its own."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import anyio
import pytest

from tests.conftest import FakeProvider
from web_router._environment import environment, reads_environment
from web_router.client import AsyncWebRouter
from web_router.constants import (
    ENV_EXA_API_KEY,
    MCP_ARG_PROVIDER,
    MCP_TOOL_EXTRACT,
    MCP_TOOL_SEARCH,
    PROVIDER_EXA,
    PROVIDER_FIRECRAWL,
)
from web_router.constants_dotenv import MSG_DATA_API_CREDENTIAL_UNREAD, MSG_DOTENV_PREFIX
from web_router.constants_live_data import MCP_TOOL_LIVE_DATA, MCP_TOOL_LIVE_DATA_SOURCES
from web_router.constants_mcp_context import ENV_MCP_TOOLS
from web_router.constants_mcp_instructions import MCP_MSG_KEY_HINT_CALLER
from web_router.constants_merchant import MSG_NEEDS_PROFILE
from web_router.constants_oxylabs_classic import MSG_OXYLABS_NO_CREDENTIALS
from web_router.exceptions import ConfigurationError
from web_router.exceptions_typed import AllProvidersFailedError
from web_router.mcp.env_credentials import credential_variables
from web_router.mcp.identity import LOCAL, Principal
from web_router.mcp.messages import error_text
from web_router.mcp.server import call_tool
from web_router.mcp.tools import WebRouterTools
from web_router.registry import register_provider, unregister_provider

CALLS: list[tuple[str, dict[str, Any]]] = [
    (MCP_TOOL_SEARCH, {"query": "q", MCP_ARG_PROVIDER: PROVIDER_EXA}),
    (MCP_TOOL_EXTRACT, {"urls": ["https://example.com"], MCP_ARG_PROVIDER: PROVIDER_FIRECRAWL}),
    (MCP_TOOL_LIVE_DATA, {"source": "books_pdp", "inputs": {"url": "https://example.com"}}),
    (MCP_TOOL_LIVE_DATA_SOURCES, {}),
]
CALLER = Principal("caller", frozenset(tool for tool, _ in CALLS))
PROBE = "env-probe"
VARIABLE = r"\b[A-Z][A-Z0-9]*_[A-Z0-9_]+\b"


@pytest.fixture(autouse=True)
def server_dotenv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The server's own ``.env`` beside it, setting every variable, and none of them in its environment."""
    for name in credential_variables():
        monkeypatch.delenv(name, raising=False)
    (tmp_path / ".env").write_text("".join(f"{name}=test-dotenv-value\n" for name in credential_variables()))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(ENV_MCP_TOOLS, ",".join(tool for tool, _ in CALLS))
    return tmp_path


async def _error(tools: WebRouterTools, tool: str, arguments: dict[str, Any], principal: Principal) -> str:
    result = await call_tool(tools, tool, arguments, principal)
    assert result.is_error
    return str(result.content)


@pytest.mark.parametrize(("tool", "arguments"), CALLS, ids=[tool for tool, _ in CALLS])
async def test_errors_for_a_caller_name_only_the_callers_own_configuration(
    tool: str, arguments: dict[str, Any], server_dotenv: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tools = WebRouterTools(AsyncWebRouter(use_environment=False))
    shown = await _error(tools, tool, arguments, CALLER)
    (server_dotenv / ".env").unlink()
    monkeypatch.setenv(ENV_EXA_API_KEY, "test-search-key-server")

    assert MSG_DOTENV_PREFIX not in shown and str(server_dotenv) not in shown
    assert await _error(tools, tool, arguments, CALLER) == shown


@pytest.mark.parametrize(("tool", "arguments"), CALLS, ids=[tool for tool, _ in CALLS])
async def test_a_callers_missing_key_points_only_to_their_own_configuration(
    tool: str, arguments: dict[str, Any]
) -> None:
    shown = await _error(WebRouterTools(AsyncWebRouter(use_environment=False)), tool, arguments, CALLER)

    assert shown.count(MCP_MSG_KEY_HINT_CALLER) == 1
    assert not re.search(VARIABLE, shown) and "provider_config" not in shown, shown


@pytest.mark.parametrize(
    ("message", "kept"),
    [
        (MSG_DATA_API_CREDENTIAL_UNREAD.format(vendor="acme", what="a token", name="token"), "acme needs a token."),
        (MSG_OXYLABS_NO_CREDENTIALS, "Oxylabs live data needs a credential."),
        (MSG_NEEDS_PROFILE.format(domain="shop.example"), "shop.example requires the caller's agent profile URL."),
    ],
    ids=["data-api", "oxylabs", "merchant"],
)
def test_a_callers_missing_setting_keeps_what_is_missing_and_points_only_to_their_own_configuration(
    message: str, kept: str
) -> None:
    with environment(False):
        assert error_text(ConfigurationError(message)) == kept + MCP_MSG_KEY_HINT_CALLER


def test_a_backends_error_quoted_to_a_caller_is_left_whole() -> None:
    quoted = 'HTTP 401: {"error": "Invalid key. Set the EXA_API_KEY environment variable and retry"}'
    error = AllProvidersFailedError(PROVIDER_EXA, f"every backend failed: {{'exa': '{quoted}'}}", {})
    with environment(False):
        shown = error_text(error)

    assert quoted in shown and MCP_MSG_KEY_HINT_CALLER not in shown


async def test_a_stdio_servers_missing_key_still_names_its_own_dotenv(server_dotenv: Path) -> None:
    shown = await _error(WebRouterTools(), *CALLS[0], LOCAL)

    assert MSG_DOTENV_PREFIX in shown and str(server_dotenv) in shown
    assert MCP_MSG_KEY_HINT_CALLER not in shown


class _EnvProbe(FakeProvider):
    """Records, per query, whether the environment was read once every call had started."""

    name = PROBE
    started: list[str] = []  # noqa: RUF012
    reads: dict[str, bool] = {}  # noqa: RUF012
    all_started: anyio.Event

    async def _asearch(self, request: Any) -> Any:
        self.started.append(request.query)
        if len(self.started) == 3:
            self.all_started.set()
        await self.all_started.wait()
        self.reads[request.query] = reads_environment()
        return self._respond(request)


async def test_parallel_calls_from_two_callers_and_a_stdio_server_each_keep_their_own_environment_setting() -> None:
    register_provider(PROBE, _EnvProbe)
    _EnvProbe.started, _EnvProbe.reads, _EnvProbe.all_started = [], {}, anyio.Event()
    config = {PROBE: {"api_key": "test-probe-key"}}
    runs = [
        (WebRouterTools(AsyncWebRouter(PROBE, provider_config=config, use_environment=False)), CALLER, "alice"),
        (WebRouterTools(AsyncWebRouter(PROBE, provider_config=config)), LOCAL, "stdio"),
        (WebRouterTools(AsyncWebRouter(PROBE, provider_config=config, use_environment=False)), CALLER, "bob"),
    ]
    try:
        with anyio.fail_after(5):
            async with anyio.create_task_group() as group:
                for tools, principal, query in runs:
                    arguments = {"query": query, MCP_ARG_PROVIDER: PROBE}
                    group.start_soon(call_tool, tools, MCP_TOOL_SEARCH, arguments, principal)
    finally:
        unregister_provider(PROBE)

    assert _EnvProbe.reads == {"alice": False, "stdio": True, "bob": False}
    assert reads_environment()
