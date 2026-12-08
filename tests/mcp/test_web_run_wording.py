"""``web_run`` asks for one thing per call only where its router can pick research; elsewhere it says it searches."""

from __future__ import annotations

from typing import Any

import pytest

from tests.mcp.env_helpers import OPENED_UP
from web_router.constants import ENV_NIMBLE_API_KEY, MCP_DESC_RESEARCH_STATUS, MCP_TOOL_RESEARCH_STATUS
from web_router.constants_mcp import (
    MCP_DESC_RESEARCH_STATUS_ROUTED,
    MCP_DESC_WEB_RUN,
    MCP_DESC_WEB_RUN_ROUTED,
    MCP_TOOL_WEB_RUN,
    MCP_WEB_RUN_PROMPT_ROUTED,
    MCP_WEB_RUN_PROPERTIES,
)
from web_router.constants_mcp_context import ENV_MCP_TOOLS
from web_router.mcp import web_run_text
from web_router.mcp.routing_config import McpRouting
from web_router.mcp.tools import WebRouterTools

ROUTED_INSTRUCTION = "Use `web_run` for each thing you need"


@pytest.fixture(autouse=True)
def defaults(no_keys: None, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (*OPENED_UP, ENV_MCP_TOOLS):
        monkeypatch.delenv(name, raising=False)


def _listed(tools: WebRouterTools) -> dict[str, Any]:
    return {tool.name: tool for tool in tools.list_tools()}


def _wording(tools: WebRouterTools) -> tuple[str, str, bool]:
    web_run = _listed(tools)[MCP_TOOL_WEB_RUN]
    return (
        web_run.description or "",
        web_run.input_schema["properties"]["prompt"]["description"],
        (ROUTED_INSTRUCTION in tools.instructions()),
    )


def test_with_no_router_web_run_says_it_searches(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_NIMBLE_API_KEY, "fake")
    tools = WebRouterTools(routing=McpRouting())

    assert not web_run_text.routes(tools.routing)
    assert _wording(tools) == (MCP_DESC_WEB_RUN, MCP_WEB_RUN_PROPERTIES["prompt"]["description"], False)
    assert "by default a search" in MCP_DESC_WEB_RUN
    assert "max_cost_usd" in MCP_DESC_WEB_RUN


def test_a_router_with_no_research_backend_keeps_the_search_wording() -> None:
    tools = WebRouterTools(routing=McpRouting(router="data-driven"))

    assert not web_run_text.routes(tools.routing)
    assert _wording(tools) == (MCP_DESC_WEB_RUN, MCP_WEB_RUN_PROPERTIES["prompt"]["description"], False)


def test_a_router_that_can_pick_research_gets_the_one_thing_per_call_wording(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_NIMBLE_API_KEY, "fake")
    tools = WebRouterTools(routing=McpRouting(router="data-driven"))

    assert web_run_text.routes(tools.routing)
    assert _wording(tools) == (MCP_DESC_WEB_RUN_ROUTED, MCP_WEB_RUN_PROMPT_ROUTED, True)
    assert "billed" in MCP_DESC_WEB_RUN_ROUTED
    assert "max_cost_usd" in MCP_DESC_WEB_RUN_ROUTED


@pytest.mark.parametrize("router", [None, "data-driven"])
def test_the_status_tools_name_web_run_only_when_it_can_start_a_run(
    monkeypatch: pytest.MonkeyPatch, router: str | None
) -> None:
    monkeypatch.setenv(ENV_NIMBLE_API_KEY, "fake")
    tools = WebRouterTools(routing=McpRouting(router=router))

    description = _listed(tools)[MCP_TOOL_RESEARCH_STATUS].description
    expected = MCP_DESC_RESEARCH_STATUS_ROUTED if router else MCP_DESC_RESEARCH_STATUS

    assert description == expected.format(wait=tools.research_wait)


def test_the_instructions_leave_web_run_out_when_it_is_not_served(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_NIMBLE_API_KEY, "fake")
    monkeypatch.setenv(ENV_MCP_TOOLS, "search,extract,research,research_status")
    tools = WebRouterTools(routing=McpRouting(router="data-driven"))

    assert MCP_TOOL_WEB_RUN not in tools.served
    assert ROUTED_INSTRUCTION not in tools.instructions()
