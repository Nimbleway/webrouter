"""A caller's tools take the server's ceiling but not its router: ``web_run`` plans with the caller's own router."""

from __future__ import annotations

from typing import Any

import pytest

from tests.mcp.conftest import CONFIG, Table, ok_on, outcome
from web_router.client import AsyncWebRouter
from web_router.constants_data_driven import DATA_DRIVEN_ROUTER_NAME
from web_router.constants_mcp import ENV_MCP_MAX_COST_USD, ENV_MCP_ROUTER, MCP_TOOL_BUDGET_STATUS, MCP_TOOL_WEB_RUN
from web_router.mcp.server import list_tools
from web_router.mcp.tools import WebRouterTools


def _caller() -> WebRouterTools:
    return WebRouterTools(AsyncWebRouter(use_environment=False, provider_config=CONFIG))


def _shown(tools: WebRouterTools) -> tuple[dict[str, Any], str | None]:
    routing = {key: value for key, value in tools.capabilities_routing().items() if key != "budget"}  # times move
    return routing, next(tool.description for tool in list_tools(tools).tools if tool.name == MCP_TOOL_WEB_RUN)


def test_the_servers_router_changes_nothing_a_caller_is_shown(monkeypatch: pytest.MonkeyPatch) -> None:
    without = _shown(_caller())
    monkeypatch.setenv(ENV_MCP_ROUTER, DATA_DRIVEN_ROUTER_NAME)

    assert _shown(_caller()) == without
    assert WebRouterTools().routing.router_name == DATA_DRIVEN_ROUTER_NAME  # control: a server that reads it


async def test_the_servers_ceiling_still_holds_a_caller(
    members: list[str], priced: Table, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ENV_MCP_ROUTER, DATA_DRIVEN_ROUTER_NAME)
    monkeypatch.setenv(ENV_MCP_MAX_COST_USD, "0.05")
    priced.update(first=0.04)
    tools = _caller()

    await ok_on(tools, "search", query="q", provider="first")
    failed, message = await outcome(tools, "search", query="q", provider="first")

    assert failed and "Nothing fits the budget" in message
    await ok_on(_caller(), "search", query="q", provider="first")  # another caller's tools: a ceiling of their own
    assert (await ok_on(tools, MCP_TOOL_BUDGET_STATUS))["ceiling"]["max_cost_usd"] == 0.05
