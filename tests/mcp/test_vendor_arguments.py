"""``vendor`` on the MCP tools: the argument listed, the older ``provider`` still taken, and both names in answers."""

from __future__ import annotations

import json
from typing import Any

import pytest

from tests.mcp.conftest import FAKE, data_driven, ok_on
from web_router.client import AsyncWebRouter
from web_router.constants import (
    MCP_TOOL_ANSWER,
    MCP_TOOL_BROWSE,
    MCP_TOOL_BROWSER_OPEN,
    MCP_TOOL_EXTRACT,
    MCP_TOOL_RESEARCH,
    MCP_TOOL_SEARCH,
)
from web_router.constants_live_data import MCP_TOOL_LIVE_DATA, MCP_TOOL_LIVE_DATA_SOURCE, MCP_TOOL_LIVE_DATA_SOURCES
from web_router.constants_mcp import MCP_TOOL_WEB_RUN
from web_router.constants_mcp_context import MCP_OUTPUT_SCHEMAS
from web_router.mcp.caller_view import listed_tools
from web_router.mcp.server import call_tool, list_tools
from web_router.mcp.tools import WebRouterTools

CALLS = [
    (MCP_TOOL_SEARCH, {"query": "q"}),
    (MCP_TOOL_EXTRACT, {"urls": ["https://example.com"]}),
    (MCP_TOOL_ANSWER, {"query": "q"}),
    (MCP_TOOL_RESEARCH, {"query": "q"}),
    (MCP_TOOL_BROWSE, {"task": "t"}),
    (MCP_TOOL_LIVE_DATA_SOURCES, {}),
    (MCP_TOOL_LIVE_DATA_SOURCE, {"name": "books_pdp"}),
    (MCP_TOOL_LIVE_DATA, {"source": "books_pdp", "inputs": {"url": "https://example.com/p/1"}}),
]
"""A call to every tool that takes a vendor and answers without Playwright; ``browser_open`` has its own test."""


@pytest.mark.parametrize("name", ["vendor", "provider"])
@pytest.mark.parametrize(("tool", "arguments"), CALLS)
async def test_either_name_picks_the_backend_and_the_answer_says_both(
    tools: WebRouterTools, tool: str, arguments: dict[str, Any], name: str
) -> None:
    result = await call_tool(tools, tool, {**arguments, name: FAKE})

    assert not result.is_error, result.content[0].text
    payload = json.loads(result.content[0].text)
    assert payload["vendor"] == payload["provider"] == FAKE


@pytest.mark.parametrize("name", ["vendor", "provider"])
@pytest.mark.parametrize(("tool", "arguments"), [*CALLS, (MCP_TOOL_BROWSER_OPEN, {})])
async def test_either_name_reaches_the_registry(
    tools: WebRouterTools, tool: str, arguments: dict[str, Any], name: str
) -> None:
    """A name nobody registered is refused by the library, so the argument was passed on, not dropped."""
    result = await call_tool(tools, tool, {**arguments, name: "nobody"})

    assert result.is_error and "nobody" in result.content[0].text


@pytest.mark.parametrize(("tool", "arguments"), [*CALLS, (MCP_TOOL_BROWSER_OPEN, {})])
async def test_both_names_together_are_refused(tools: WebRouterTools, tool: str, arguments: dict[str, Any]) -> None:
    result = await call_tool(tools, tool, {**arguments, "vendor": FAKE, "provider": FAKE})

    assert result.is_error and "not both" in result.content[0].text


@pytest.mark.parametrize("arguments", [{"vendor": None}, {"vendor": None, "provider": FAKE}, {"provider": None}])
async def test_a_null_name_counts_as_unset(tools: WebRouterTools, arguments: dict[str, Any]) -> None:
    result = await call_tool(tools, MCP_TOOL_SEARCH, {"query": "q", **arguments})

    assert not result.is_error, result.content[0].text


async def test_a_tool_that_picks_no_backend_takes_neither_name(tools: WebRouterTools) -> None:
    for name in ("vendor", "provider"):
        result = await call_tool(tools, MCP_TOOL_WEB_RUN, {"prompt": "q", name: FAKE})
        assert result.is_error and "does not take" in result.content[0].text


async def test_only_the_vendor_name_is_advertised(
    tools: WebRouterTools, monkeypatch: pytest.MonkeyPatch, all_runnable: None
) -> None:
    monkeypatch.setenv("TAVILY_API_KEY", "fake")
    caller = WebRouterTools(AsyncWebRouter(FAKE, use_environment=False))

    for listed in (list_tools(tools).tools, listed_tools(caller)):
        by_name = {tool.name: tool.input_schema["properties"] for tool in listed}
        assert "vendor" in by_name[MCP_TOOL_SEARCH]
        assert all("provider" not in properties for properties in by_name.values())
    refusal = await call_tool(tools, MCP_TOOL_SEARCH, {"query": "q", "freshness": "week"})
    assert "vendor" in refusal.content[0].text and "provider" not in refusal.content[0].text
    assert all("vendor" in schema["properties"] for schema in MCP_OUTPUT_SCHEMAS.values())


@pytest.mark.usefixtures("no_keys")
async def test_a_catalogue_row_and_a_dry_run_name_vendors_too(tools: WebRouterTools) -> None:
    listing = json.loads((await call_tool(tools, MCP_TOOL_LIVE_DATA_SOURCES, {})).content[0].text)
    assert {row["vendor"] for row in listing["sources"]} == {FAKE}

    plan = await ok_on(data_driven(), MCP_TOOL_WEB_RUN, prompt="latest on solar", dry_run=True)
    assert plan["vendors"] == plan["providers"]
