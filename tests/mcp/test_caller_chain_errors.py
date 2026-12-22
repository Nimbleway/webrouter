"""Errors for a caller name only the caller's own configuration, when a chain of backends fails too."""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tests.conftest import FakeExtractProvider
from tests.test_timeout import _Hangs
from web_router._environment import environment
from web_router.client import AsyncWebRouter
from web_router.constants import ENV_OBSCURA_PATH, MCP_TOOL_EXTRACT, MCP_TOOL_SEARCH, PROVIDER_EXA
from web_router.constants_mcp import ENV_MCP_TIME_LIMIT_S
from web_router.constants_mcp_context import ENV_MCP_TOOLS
from web_router.constants_mcp_instructions import MCP_MSG_KEY_HINT_CALLER
from web_router.exceptions import ConfigurationError, DeadlineExceededError, ProviderError
from web_router.exceptions_typed import AllProvidersFailedError
from web_router.mcp.env_credentials import credential_variables
from web_router.mcp.identity import Principal
from web_router.mcp.messages import error_text
from web_router.mcp.server import call_tool
from web_router.mcp.tools import WebRouterTools
from web_router.registry import register_extract_provider, unregister_extract_provider
from web_router.types import ExtractRequest, ExtractResponse

CALLER = Principal("caller", frozenset({MCP_TOOL_SEARCH, MCP_TOOL_EXTRACT}))
VARIABLE = r"\b[A-Z][A-Z0-9]*_[A-Z0-9_]+\b"
VENDOR = "HTTP 500: put it on PATH or set OBSCURA_PATH to its path"
CHAINS = [
    (MCP_TOOL_SEARCH, ["exa", "tavily"], {"query": "q"}, ["exa", "tavily"]),
    (MCP_TOOL_EXTRACT, ["exa", "firecrawl"], {"urls": ["https://example.com"]}, ["firecrawl"]),
]


@pytest.fixture(autouse=True)
def no_server_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in credential_variables():
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(ENV_MCP_TOOLS, ",".join(CALLER.tools or ()))


@pytest.mark.parametrize(("tool", "chain", "arguments", "missing"), CHAINS, ids=[tool for tool, *_ in CHAINS])
async def test_a_callers_failed_chain_names_each_backend_lacking_a_key_and_only_their_own_configuration(
    tool: str, chain: list[str], arguments: dict[str, Any], missing: list[str]
) -> None:
    router = AsyncWebRouter(provider_config={"auto": {"chain": {tool: chain}}}, use_environment=False)
    result = await call_tool(WebRouterTools(router), tool, arguments, CALLER)
    shown = "".join(getattr(part, "text", "") for part in result.content)

    assert result.is_error
    assert all(f"No API key for provider '{name}'" in shown for name in missing), shown
    assert not re.search(VARIABLE, shown) and "provider_config" not in shown, shown
    assert shown.count(MCP_MSG_KEY_HINT_CALLER) == 1


def test_a_vendors_text_in_a_callers_failed_chain_is_left_whole() -> None:
    quoted = 'HTTP 401: {"error": "Invalid key. Set the EXA_API_KEY environment variable and retry"}'
    missing = ConfigurationError("No API key for provider 'tavily'. Set the TAVILY_API_KEY environment variable.")
    failures = {PROVIDER_EXA: ProviderError(PROVIDER_EXA, quoted), "tavily": missing}
    message = "; ".join(f"{name}: {exc}" for name, exc in failures.items())
    with environment(False):
        shown = error_text(AllProvidersFailedError(PROVIDER_EXA, message, failures))

    assert quoted in shown and "TAVILY_API_KEY" not in shown
    assert shown.count(MCP_MSG_KEY_HINT_CALLER) == 1


@pytest.mark.parametrize("listed", ["; ".join, lambda entries: str(dict(entry.split(": ", 1) for entry in entries))])
def test_only_a_members_own_entry_is_rewritten_in_a_callers_failed_chain(listed: Any) -> None:
    with environment(False):
        missing = ConfigurationError("No API key for provider 'tavily'. Set the TAVILY_API_KEY environment variable.")
        failures = {PROVIDER_EXA: ProviderError(PROVIDER_EXA, f"HTTP 400: {missing}"), "tavily": missing}
        message = listed([f"{name}: {error}" for name, error in failures.items()])
        shown = error_text(AllProvidersFailedError(PROVIDER_EXA, message, failures))

    assert shown.count("TAVILY_API_KEY") == 1 and f"HTTP 400: {missing}" in shown


def test_a_members_name_inside_a_vendors_text_is_not_taken_for_its_entry() -> None:
    with environment(False):
        missing = ConfigurationError("No API key for provider 'zp'. Set the ZP_API_KEY environment variable.")
        failures = {"p": ProviderError("p", f"HTTP 400 echo zp: {missing}"), "zp": missing}
        message = "; ".join(f"{name}: {error}" for name, error in failures.items())
        shown = error_text(AllProvidersFailedError("p", message, failures))

    assert shown.count("ZP_API_KEY") == 1 and f"echo zp: {missing}" in shown


def test_a_members_entry_quoted_in_an_earlier_backends_text_is_left_whole() -> None:
    with environment(False):
        missing = ConfigurationError("No API key for provider 'tavily'. Set the TAVILY_API_KEY environment variable.")
        failures = {PROVIDER_EXA: ProviderError(PROVIDER_EXA, f"HTTP 400 x; tavily: {missing}"), "tavily": missing}
        message = "; ".join(f"{name}: {error}" for name, error in failures.items())
        shown = error_text(AllProvidersFailedError(PROVIDER_EXA, message, failures))

    assert shown.count("TAVILY_API_KEY") == 1 and f"x; tavily: {missing}" in shown


class _VendorFails(FakeExtractProvider):
    name = "vendorfails"

    async def _aextract(self, request: ExtractRequest, urls: list[str]) -> ExtractResponse:
        raise ProviderError(self.name, VENDOR)


class _RunsOut(FakeExtractProvider):
    name = "runsout"

    async def _aextract(self, request: ExtractRequest, urls: list[str]) -> ExtractResponse:
        raise DeadlineExceededError(self.name, 0.5)


@pytest.fixture
def late_chain(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.delenv(ENV_OBSCURA_PATH, raising=False)
    monkeypatch.setenv(ENV_MCP_TIME_LIMIT_S, "0.5")
    for provider in (_VendorFails, _Hangs, _RunsOut):
        register_extract_provider(provider.name, provider)
    yield
    for provider in (_VendorFails, _Hangs, _RunsOut):
        unregister_extract_provider(provider.name)


@pytest.mark.usefixtures("late_chain")
@pytest.mark.parametrize("last", ["hangs", "runsout"])
async def test_a_callers_chain_out_of_time_names_only_their_own_configuration_and_leaves_a_vendors_text_whole(
    last: str,
) -> None:
    chain = {"auto": {"chain": {MCP_TOOL_EXTRACT: ["vendorfails", "obscura", last]}}}
    router = AsyncWebRouter(provider_config=chain, use_environment=False)
    result = await call_tool(WebRouterTools(router), MCP_TOOL_EXTRACT, {"urls": ["https://example.com"]}, CALLER)
    shown = "".join(getattr(part, "text", "") for part in result.content)

    assert result.is_error and "Before it ran out" in shown and "no `obscura` binary found" in shown, shown
    assert VENDOR in shown and shown.count(ENV_OBSCURA_PATH) == 1 and "provider_config" not in shown, shown
    assert shown.count(MCP_MSG_KEY_HINT_CALLER) == 1
