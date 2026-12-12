"""The methods and pollers web_run advertises are reachable on that server."""

from __future__ import annotations

from typing import Any

import pytest

from tests.mcp.conftest import ok_on, outcome
from tests.mcp.env_helpers import OPENED_UP
from tests.test_data_driven_tiers import FIND_ON_SITE, RESEARCH
from web_router.constants import ENV_BROWSER_USE_API_KEY, ENV_NIMBLE_API_KEY
from web_router.constants_mcp_context import ENV_MCP_TOOLS
from web_router.constants_mcp_env import ENV_MCP_PROFILE
from web_router.mcp.routing_config import McpRouting
from web_router.mcp.tools import WebRouterTools


@pytest.fixture(autouse=True)
def defaults(no_keys: None, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (*OPENED_UP, ENV_MCP_TOOLS):
        monkeypatch.delenv(name, raising=False)


def _listed(tools: WebRouterTools) -> dict[str, Any]:
    return {tool.name: tool for tool in tools.list_tools()}


def test_no_router_describes_search_and_leaves_the_status_tools_to_the_direct_starters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(ENV_NIMBLE_API_KEY, "fake")
    tools = WebRouterTools(routing=McpRouting())
    listed = _listed(tools)
    assert "default a search" in listed["web_run"].description
    assert "research" not in listed["web_run"].input_schema["properties"]["prompt"]["description"]
    assert "web_run" not in listed["research_status"].description
    assert "Use `web_run`" not in tools.instructions()


@pytest.mark.parametrize(
    ("profile", "allowlist", "browse", "research_key", "choices", "prompt", "expected"),
    [
        ("slim", "", True, True, "search, extract, research", FIND_ON_SITE, "extract"),
        ("full", "web_run,search,extract", True, True, "search, extract", RESEARCH, "search"),
        ("full", "", True, False, "search, extract, browse", FIND_ON_SITE, "browse"),
        ("full", "", False, True, "search, extract, research", FIND_ON_SITE, "extract"),
        ("full", "", True, True, "search, extract, research, browse", RESEARCH, "research"),
    ],
)
async def test_wording_and_dry_run_use_the_served_methods(
    monkeypatch: pytest.MonkeyPatch,
    profile: str,
    allowlist: str,
    browse: bool,
    research_key: bool,
    choices: str,
    prompt: str,
    expected: str,
) -> None:
    monkeypatch.setenv(ENV_MCP_PROFILE, profile)
    monkeypatch.setenv(ENV_MCP_TOOLS, allowlist)
    monkeypatch.setenv(ENV_BROWSER_USE_API_KEY, "fake")
    if research_key:
        monkeypatch.setenv(ENV_NIMBLE_API_KEY, "fake")
    tools = WebRouterTools(routing=McpRouting(router="data-driven", router_config={"browse": browse}))
    listed = _listed(tools)
    description = listed["web_run"].description
    assert f"({choices})" in description
    assert "one thing per call" in description and "max_cost_usd" in description
    assert "Use `web_run`" in tools.instructions()
    for method in ("research", "browse"):
        status = f"{method}_status"
        assert (status in description) == (method in choices)
        if status in listed:
            assert ("web_run" in listed[status].description) == (method in choices)
    assert ("Read cited pages with `extract`" in description) == ("research" in choices)
    plan = await ok_on(tools, "web_run", prompt=prompt, dry_run=True)
    assert plan["tool"] == expected
    assert all(cid.split(":")[0] in tools.served for cid in plan["decision"]["offered"])


@pytest.mark.parametrize("allowlist", ["research", "research_status,browse_status"])
def test_hidden_web_run_is_never_named_as_a_starter(monkeypatch: pytest.MonkeyPatch, allowlist: str) -> None:
    monkeypatch.setenv(ENV_MCP_TOOLS, allowlist)
    monkeypatch.setenv(ENV_NIMBLE_API_KEY, "fake")
    tools = WebRouterTools(routing=McpRouting(router="data-driven", router_config={"browse": True}))
    assert "web_run" not in tools.instructions()
    for name, tool in _listed(tools).items():
        if name.endswith("_status"):
            assert "web_run" not in tool.description
            if name.removesuffix("_status") not in tools.served:
                assert "existing" in tool.description


def test_research_without_extract_directs_citation_checks_to_another_reader(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_MCP_TOOLS, "research,web_run")
    monkeypatch.setenv(ENV_NIMBLE_API_KEY, "fake")
    tools = WebRouterTools(routing=McpRouting(router="data-driven"))
    description = _listed(tools)["web_run"].description
    assert "another page reader" in description and "`extract`" not in description


@pytest.mark.parametrize("dry_run", [True, False])
async def test_static_search_cannot_be_previewed_or_run_when_hidden(
    monkeypatch: pytest.MonkeyPatch,
    dry_run: bool,
) -> None:
    monkeypatch.setenv(ENV_MCP_TOOLS, "web_run")
    tools = WebRouterTools(routing=McpRouting())
    assert "No method" in _listed(tools)["web_run"].description
    failed, message = await outcome(tools, "web_run", prompt="a fact", dry_run=dry_run)
    assert failed and "planned search" in message
