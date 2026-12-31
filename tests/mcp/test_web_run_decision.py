"""How much of its routing decision a ``web_run`` result carries: ``WEB_ROUTER_MCP_DECISION``."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from tests.mcp.conftest import URL, Table, data_driven, ok_on, routed
from web_router.constants_mcp import MCP_TOOL_WEB_RUN
from web_router.constants_mcp_env import ENV_MCP_DECISION, MCP_DECISION_BRIEF_FIELDS
from web_router.exceptions import ConfigurationError


@pytest.mark.usefixtures("members")
async def test_a_run_carries_only_the_brief_decision_by_default(priced: Table) -> None:
    priced.update(first=0.01)
    shaped = await ok_on(data_driven(), MCP_TOOL_WEB_RUN, prompt=f"read {URL}")
    assert shaped["tool"] == "extract" and shaped["handle"]
    assert set(shaped["decision"]) <= MCP_DECISION_BRIEF_FIELDS
    assert {"decision_id", "router"} <= set(shaped["decision"])


@pytest.mark.usefixtures("members", "priced")
async def test_a_brief_decision_says_when_the_budget_set_the_routers_method_aside(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def price(provider: str, method: str, mode: str | None = None) -> SimpleNamespace:
        usd = 1.0 if method == "research" else 0.001
        speed = {"latency_p50_s": 1.0, "latency_p90_s": 2.0}
        return SimpleNamespace(
            unit="per_1k", default=False, estimate_usd=usd, estimate_is_floor=False, mode=mode, **speed
        )

    monkeypatch.setattr("web_router.prices.price", price)
    prompt = "deep research: how did merger policy change between 2015 and 2025 and why"
    fits = await ok_on(data_driven(), MCP_TOOL_WEB_RUN, prompt=prompt)
    assert fits["tool"] == "research" and "budget" not in fits["decision"]["reason"]
    capped = await ok_on(data_driven(), MCP_TOOL_WEB_RUN, prompt=prompt, max_cost_usd=0.02)
    assert capped["tool"] == "search" and "budget" in capped["decision"]["reason"]


@pytest.mark.usefixtures("members")
async def test_a_run_with_no_router_carries_only_the_decision_id() -> None:
    shaped = await ok_on(routed(), MCP_TOOL_WEB_RUN, prompt="q")
    assert set(shaped["decision"]) == {"decision_id"}


@pytest.mark.usefixtures("members", "full_decision")
async def test_full_restores_the_whole_decision_on_a_run(priced: Table) -> None:
    priced.update(first=0.01)
    shaped = await ok_on(data_driven(), MCP_TOOL_WEB_RUN, prompt=f"read {URL}")
    assert shaped["decision"]["ran"] == 0 and shaped["decision"]["estimated_cost_usd"] == 0.01
    assert {"decision_id", "router", "reason"} < set(shaped["decision"])


@pytest.mark.usefixtures("full_decision")
async def test_web_run_holds_its_own_cap(members: list[str], priced: Table) -> None:
    priced.update(first=0.04, second=0.01, third=0.01)
    shaped = await ok_on(routed(), MCP_TOOL_WEB_RUN, prompt="q", max_cost_usd=0.02)
    assert members == ["second"], "first does not fit the call's own cap"
    assert shaped["decision"]["estimated_cost_usd"] == 0.01


@pytest.mark.usefixtures("members")
async def test_a_dry_run_plan_carries_the_whole_decision_even_when_runs_are_brief() -> None:
    plan = await ok_on(data_driven(), MCP_TOOL_WEB_RUN, prompt=f"read {URL}", dry_run=True)
    assert plan["decision"]["offered"] and plan["decision"]["merged"]


def test_a_value_the_switch_does_not_take_stops_the_server_at_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_MCP_DECISION, "short")
    with pytest.raises(ConfigurationError, match=ENV_MCP_DECISION):
        data_driven()
