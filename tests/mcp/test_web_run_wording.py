"""The methods and pollers web_run advertises are reachable on that server."""

from __future__ import annotations

from typing import Any

import pytest

from tests.mcp.conftest import ok_on, outcome
from tests.mcp.env_helpers import OPENED_UP
from web_router.constants import ENV_BROWSER_USE_API_KEY, ENV_NIMBLE_API_KEY
from web_router.constants_mcp_context import ENV_MCP_TOOLS
from web_router.constants_mcp_env import ENV_MCP_PROFILE
from web_router.mcp.routing_config import McpRouting
from web_router.mcp.tools import WebRouterTools
from web_router.mcp.web_run_text import eligible
from web_router.routing import registry
from web_router.routing.contract import RouteDecision

RESEARCH = "Write a detailed report comparing every major cloud provider's GPU pricing over the past three years"
FIND_ON_SITE = "find the recall for strollers on https://www.cpsc.gov/Recalls"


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
    assert "one thing per call" in description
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


async def test_a_plan_for_a_hidden_method_is_shown_by_a_dry_run_and_never_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_MCP_TOOLS, "web_run")
    tools = WebRouterTools(routing=McpRouting())
    assert "No method" in _listed(tools)["web_run"].description
    plan = await ok_on(tools, "web_run", prompt="a fact", dry_run=True)
    assert plan["tool"] == "search" and "planned search" in plan["not_served"]
    failed, message = await outcome(tools, "web_run", prompt="a fact")
    assert failed and "planned search" in message


async def test_a_served_plan_carries_no_not_served_note(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_NIMBLE_API_KEY, "fake")
    plan = await ok_on(WebRouterTools(routing=McpRouting()), "web_run", prompt="a fact", dry_run=True)
    assert plan["tool"] == "search" and "not_served" not in plan


@pytest.mark.parametrize("router", ["cheapest_first", "optimize_for"])
def test_a_search_only_router_is_described_as_a_search_and_not_steered_to(
    monkeypatch: pytest.MonkeyPatch, router: str
) -> None:
    monkeypatch.setenv(ENV_NIMBLE_API_KEY, "fake")
    config = {"optimize_for": "cost"} if router == "optimize_for" else None
    tools = WebRouterTools(routing=McpRouting(router=router, router_config=config))
    description = _listed(tools)["web_run"].description
    assert description.startswith("A search") and "across sources" not in description and "a page" not in description
    assert "Use `web_run`" not in tools.instructions()


def test_a_data_driven_router_without_research_offers_no_cross_source_lists(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_MCP_TOOLS, "web_run,search,extract")
    monkeypatch.setenv(ENV_NIMBLE_API_KEY, "fake")
    description = _listed(WebRouterTools(routing=McpRouting(router="data-driven")))["web_run"].description
    assert "a fact or a page" in description and "across sources" not in description


def test_browse_wording_says_a_bill_can_pass_the_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_MCP_PROFILE, "full")
    monkeypatch.setenv(ENV_BROWSER_USE_API_KEY, "fake")
    monkeypatch.setenv(ENV_NIMBLE_API_KEY, "fake")
    routed = McpRouting(router="data-driven", router_config={"browse": True})
    assert "bill more than `max_cost_usd`" in _listed(WebRouterTools(routing=routed))["web_run"].description
    plain = McpRouting(router="data-driven")
    assert "bill more than `max_cost_usd`" not in _listed(WebRouterTools(routing=plain))["web_run"].description


def test_a_registered_override_of_a_builtin_name_is_not_held_to_the_builtins_methods(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(ENV_NIMBLE_API_KEY, "fake")
    monkeypatch.setitem(registry._CUSTOM_ROUTERS, "optimize_for", lambda **_: lambda req: RouteDecision())
    tools = WebRouterTools(routing=McpRouting(router="optimize_for"))
    assert "research" in eligible(tools.routing, tools.served)
    assert "web_run" in _listed(tools)["research_status"].description


def test_a_fallback_chain_offers_what_its_members_can_pick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_MCP_PROFILE, "full")
    monkeypatch.setenv(ENV_BROWSER_USE_API_KEY, "fake")
    monkeypatch.setenv(ENV_NIMBLE_API_KEY, "fake")
    rules_only = McpRouting(router="fallback", router_config={"routers": ["rules"]})
    tools = WebRouterTools(routing=rules_only)
    assert set(eligible(tools.routing, tools.served)) == {"search", "extract", "research"}
    chain = {"routers": ["rules", {"name": "data-driven", "browse": True}]}
    tools = WebRouterTools(routing=McpRouting(router="fallback", router_config=chain))
    assert "browse" in eligible(tools.routing, tools.served)
    assert "answer" not in eligible(tools.routing, tools.served)


@pytest.mark.parametrize("router", [None, "optimize_for", "data-driven"])
def test_max_cost_usd_is_described_on_the_argument_alone_as_an_estimate_based_admission(
    monkeypatch: pytest.MonkeyPatch, router: str | None
) -> None:
    """A provider's final bill can exceed the estimate a call was admitted at, so nothing calls it a cap.

    The tool's own description leaves it out: named there too, it can read as an instruction to set it.
    """
    monkeypatch.setenv(ENV_NIMBLE_API_KEY, "fake")
    config = {"optimize_for": "cost"} if router == "optimize_for" else None
    web_run = _listed(WebRouterTools(routing=McpRouting(router=router, router_config=config)))["web_run"]
    field = web_run.input_schema["properties"]["max_cost_usd"]["description"]
    assert "estimated cost" in field and "can exceed" in field and "cap this call" not in field.lower()
    assert "max_cost_usd" not in web_run.description
