"""A caller's tools list every option they declare, with every choice, and an option reaches the caller's backend."""

from __future__ import annotations

from typing import Any

import pytest
from jsonschema import validate

from web_router.cache import AsyncMemoryCacheStore
from web_router.client import AsyncWebRouter
from web_router.constants import MCP_ARG_FORMAT, MCP_TOOL_PROPERTIES
from web_router.constants_live_data import MCP_TOOL_LIVE_DATA
from web_router.constants_mcp_args import MCP_ARG_VENDOR
from web_router.constants_mcp_context import ENV_MCP_TOOLS
from web_router.mcp.env_credentials import credential_variables
from web_router.mcp.identity import Principal
from web_router.mcp.methods import METHODS
from web_router.mcp.server import call_tool, list_tools
from web_router.mcp.tools import WebRouterTools

CALLER = Principal("caller", frozenset(METHODS))


@pytest.fixture(autouse=True)
def no_server_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in credential_variables():
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(ENV_MCP_TOOLS, ",".join(METHODS))


def _schemas(tools: WebRouterTools) -> dict[str, dict[str, Any]]:
    return {tool.name: tool.input_schema for tool in list_tools(tools, CALLER).tools}


def test_a_callers_tools_list_every_option_they_declare_with_every_choice() -> None:
    # With a cache, since max_age is declared only for a router that has one (test_cache_tools.py).
    listed = _schemas(WebRouterTools(AsyncWebRouter(use_environment=False, cache=AsyncMemoryCacheStore())))

    assert MCP_TOOL_LIVE_DATA in listed
    for tool, schema in listed.items():
        declared = MCP_TOOL_PROPERTIES.get(tool, {})
        assert {name: schema["properties"][name] for name in declared} == declared, tool


async def test_a_callers_live_data_format_reaches_their_own_backend(fake_live_data_provider: Any) -> None:
    tools = WebRouterTools(AsyncWebRouter(use_environment=False))
    arguments = {"source": "books_pdp", "inputs": {"url": "https://example.com/p/1"}, MCP_ARG_FORMAT: "html"}
    arguments[MCP_ARG_VENDOR] = "fake"
    validate(arguments, _schemas(tools)[MCP_TOOL_LIVE_DATA])
    result = await call_tool(tools, MCP_TOOL_LIVE_DATA, arguments, CALLER)

    assert not result.is_error, result.content
    assert "# Page" in str(result.content)
