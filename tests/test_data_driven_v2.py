"""``DataDrivenRouterV2``: the tool it runs, the provider-table row it picks under a budget, and the decision it hands
the merge."""

from __future__ import annotations

import pytest

from web_router import RouteRequest
from web_router.routing.contract import Budget
from web_router.routing.data_driven_v2 import DataDrivenRouterV2
from web_router.routing.data_driven_v2.router import best_row

ROWS = [
    {"arm": "a.search@low", "quality": 0.80, "cost": 0.010, "latency": 1.0},
    {"arm": "b.search@base", "quality": 0.90, "cost": 0.020, "latency": 2.0},
    {"arm": "c.search@base", "quality": 0.90, "cost": 0.015, "latency": 3.0},
    {"arm": "d.search@high", "quality": 0.95, "cost": 0.100, "latency": 1.0},
]


def _req(prompt: str, budget: float) -> RouteRequest:
    return RouteRequest(prompt=prompt, candidates=(), deadline_s=0.05, budget=Budget(max_cost_usd=budget))


@pytest.fixture(scope="module")
def router() -> DataDrivenRouterV2:
    return DataDrivenRouterV2()


def test_best_row_takes_the_best_quality_that_fits_the_budget() -> None:
    assert best_row(ROWS, 0.05)["arm"] == "c.search@base"


def test_best_row_breaks_a_quality_tie_to_the_cheaper_row() -> None:
    assert best_row(ROWS, 0.02)["arm"] == "c.search@base"


def test_best_row_with_no_budget_limit_takes_the_best_quality() -> None:
    assert best_row(ROWS, float("inf"))["arm"] == "d.search@high"


def test_best_row_is_none_when_nothing_fits() -> None:
    assert best_row(ROWS, 0.001) is None


def test_an_extract_with_no_url_runs_search(router: DataDrivenRouterV2) -> None:
    pick = router.pick("Get the full text of the latest annual report", 1.0)
    assert pick is not None and pick.tool in ("search", "research")


def test_a_research_call_too_big_for_the_budget_left_runs_search(router: DataDrivenRouterV2) -> None:
    cheapest_research = min(r["cost"] for r in router.rows["research"])
    prompt = "Write a detailed report comparing every major cloud provider's GPU pricing over the past three years"
    pick = router.pick(prompt, cheapest_research * 1.5)
    assert pick is not None and pick.tool == "search"


def test_the_picked_row_fits_the_budget_left(router: DataDrivenRouterV2) -> None:
    pick = router.pick("Who won the 2022 World Cup?", 0.01)
    assert pick is not None and pick.cost <= 0.01


def test_nothing_fits_an_empty_budget(router: DataDrivenRouterV2) -> None:
    assert router.pick("Who won the 2022 World Cup?", 0.0) is None


def test_route_with_no_budget_room_has_no_opinion(router: DataDrivenRouterV2) -> None:
    decision = router.route(_req("Who won the 2022 World Cup?", 0.0))
    assert not decision.tools and "nothing fits" in (decision.reason or "")


def test_route_names_the_tool_and_version_it_picked(router: DataDrivenRouterV2) -> None:
    decision = router.route(_req("Who won the 2022 World Cup?", 0.5))
    assert decision.tools and decision.tools[0] in ("search", "research")
    assert f"data-driven-v2 {router.version}" in (decision.reason or "")


def test_every_search_mode_it_names_is_offered_per_backend(router: DataDrivenRouterV2) -> None:
    modes = router.extra_modes
    assert "exa-deep" in modes["exa"]
    assert "browser-use-claude-sonnet-5" in modes["browser-use"]


def test_a_browse_tier_has_a_measured_cost_for_the_budget(router: DataDrivenRouterV2) -> None:
    from web_router.routing.pricing import MEASURED_COSTS

    assert any(key[0] == "browse" and key[1] == "browser-use" for key in MEASURED_COSTS)
