"""A caller's options whose choices differ per backend offer every choice, and reach the caller's own backend."""

from __future__ import annotations

from typing import Any

import pytest

from web_router.client import AsyncWebRouter
from web_router.constants import MCP_ARG_FORMAT, MCP_ARG_PROVIDER, MCP_TOOL_PROPERTIES
from web_router.constants_live_data import MCP_TOOL_LIVE_DATA
from web_router.constants_mcp_context import ENV_MCP_TOOLS
from web_router.mcp.env_credentials import credential_variables
from web_router.mcp.identity import Principal
from web_router.mcp.schema import NARROWED
from web_router.mcp.server import call_tool, list_tools
from web_router.mcp.tools import WebRouterTools

CALLER = Principal("caller", frozenset(NARROWED))


@pytest.fixture(autouse=True)
def no_server_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in credential_variables():
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(ENV_MCP_TOOLS, ",".join(NARROWED))


def _properties(tools: WebRouterTools) -> dict[str, dict[str, Any]]:
    return {tool.name: tool.input_schema["properties"] for tool in list_tools(tools, CALLER).tools}


def test_a_callers_options_offer_every_choice_whatever_the_server_serves() -> None:
    listed = _properties(WebRouterTools(AsyncWebRouter(use_environment=False)))

    assert MCP_TOOL_LIVE_DATA in listed
    for tool, properties in listed.items():
        option = NARROWED[tool][0]
        assert properties[option] == MCP_TOOL_PROPERTIES[tool][option], tool


async def test_a_callers_live_data_format_reaches_their_own_backend(fake_live_data_provider: Any) -> None:
    tools = WebRouterTools(AsyncWebRouter(use_environment=False))
    arguments = {"source": "books_pdp", "inputs": {"url": "https://example.com/p/1"}, MCP_ARG_FORMAT: "html"}
    result = await call_tool(tools, MCP_TOOL_LIVE_DATA, {**arguments, MCP_ARG_PROVIDER: "fake"}, CALLER)

    assert not result.is_error, result.content
    assert "# Page" in str(result.content)
