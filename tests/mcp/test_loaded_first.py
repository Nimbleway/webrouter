"""Claude Code holds every MCP tool back until the model searches for it, unless the tool's ``_meta`` asks otherwise.

The tools that do the web work ask; the rest wait, since each tool loaded at the start is part of every request.
"""

from __future__ import annotations

import pytest

from web_router import AsyncWebRouter
from web_router.constants_mcp_context import ENV_MCP_TOOLS
from web_router.constants_mcp_hints import MCP_LOADED_FIRST, MCP_LOADED_FIRST_ROUTED, MCP_TOOL_HINTS
from web_router.mcp.routing_config import McpRouting
from web_router.mcp.tools import WebRouterTools


def _marked(router: str | None) -> frozenset[str]:
    tools = WebRouterTools(AsyncWebRouter(), routing=McpRouting(router=router)).list_tools()
    listed = {tool.name: tool.model_dump(by_alias=True, exclude_none=True).get("_meta") for tool in tools}
    assert {mark["anthropic/alwaysLoad"] for mark in listed.values() if mark} <= {True}
    return frozenset(name for name, mark in listed.items() if mark)


@pytest.mark.parametrize("keys", ["no_keys", "every_key"])
@pytest.mark.parametrize(
    ("router", "expected"),
    [(None, {"search", "extract", "fetch_raw"}), ("data-driven", {"web_run", "fetch_raw"})],
)
def test_the_tools_that_do_the_web_work_are_loaded_at_the_start(
    request: pytest.FixtureRequest, keys: str, router: str | None, expected: set[str]
) -> None:
    request.getfixturevalue(keys)

    assert _marked(router) == expected


def test_web_run_is_loaded_at_the_start_where_no_other_tool_searches_or_reads(
    no_keys: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ENV_MCP_TOOLS, "web_run,fetch_raw")

    assert _marked(None) == {"web_run", "fetch_raw"}


def test_a_tool_that_is_not_served_is_not_asked_for(no_keys: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_MCP_TOOLS, "search,web_run")

    assert _marked(None) == {"search"}


def test_every_tool_loaded_at_the_start_exists() -> None:
    assert MCP_TOOL_HINTS.keys() >= MCP_LOADED_FIRST | MCP_LOADED_FIRST_ROUTED
