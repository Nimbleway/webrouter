"""``estimate()``: a typed call or a plan priced before it runs, without asking the router.

Offline: Exa and Tavily are keyed with fake keys and replaced (:mod:`tests.attempts_helpers`); nothing is sent.
"""

from __future__ import annotations

import pytest

from tests.attempts_helpers import CHAIN, fake_backends
from tests.candidates_helpers import Shown
from web_router import (
    AsyncWebRouter,
    Budget,
    ConfigurationError,
    InvalidParameterError,
    Plan,
    PreferredRouter,
    ResearchRequest,
    RouteDecision,
    SearchRequest,
    SharedBudget,
    WebRouter,
    prices,
)
from web_router.routing import Attempt, AttemptResult, PriceSnapshot, attempt_hooks, price_snapshot

EXA, TAVILY = prices.estimate("exa", "search"), prices.estimate("tavily", "search")


@pytest.fixture(autouse=True)
def _backends(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_backends(monkeypatch)


def test_a_typed_call_is_priced_over_autos_order() -> None:
    estimate = WebRouter(provider_config=CHAIN).estimate(SearchRequest(query="q"))
    assert [one.id for one in estimate.candidates] == ["search:exa", "search:tavily"]
    assert estimate.expected_usd == EXA and estimate.upper_bound_usd == pytest.approx(EXA + TAVILY)
    assert estimate.unpriced == () and estimate.planning_usd == 0.0 and estimate.tool == "search"


def test_under_a_cost_cap_the_order_is_the_one_the_call_runs() -> None:
    wr, budget = WebRouter(), Budget(max_cost_usd=1.0)
    with price_snapshot(PriceSnapshot(overrides={("search", "tavily", None): 0.5})):  # dearer than every other
        estimate = wr.estimate(SearchRequest(query="q"), budget=budget)
        static = [one.provider for one in wr.estimate(SearchRequest(query="q")).candidates]
        planned = list(wr.plan("q", budget=budget).providers["search"])
    ordered = [one.provider for one in estimate.candidates]
    assert ordered == planned and ordered != static and static[0] == "tavily"


def test_a_named_backend_is_its_only_attempt() -> None:
    estimate = WebRouter(provider_config=CHAIN).estimate(SearchRequest(query="q"), provider="tavily")
    assert [one.id for one in estimate.candidates] == ["search:tavily"] and estimate.upper_bound_usd == TAVILY


def test_an_unknown_price_leaves_no_upper_bound() -> None:
    request = SearchRequest(query="q", provider_options={"search_depth": "advanced"})
    estimate = WebRouter(provider_config=CHAIN).estimate(request, provider="tavily")
    assert estimate.unpriced == ("search:tavily",)
    assert estimate.expected_usd is None and estimate.upper_bound_usd is None


def test_what_the_hooks_refuse_is_not_estimated() -> None:
    with attempt_hooks(admit=lambda attempt: attempt.provider != "exa"):
        estimate = WebRouter(provider_config=CHAIN).estimate(SearchRequest(query="q"))
    assert [one.provider for one in estimate.candidates] == ["tavily"]


def test_nothing_that_can_run_estimates_nothing() -> None:
    estimate = WebRouter(provider_config=CHAIN).estimate(SearchRequest(query="q"), budget=Budget(max_cost_usd=0.0))
    assert estimate.candidates == () and estimate.expected_usd is None and estimate.upper_bound_usd == 0.0


def test_estimating_a_plan_never_asks_its_router() -> None:
    router = Shown(RouteDecision(attempts=["search:tavily", "search:exa"]))
    wr = WebRouter(provider_config=CHAIN, router=router)
    plan = wr.plan("q")
    estimate = wr.estimate(plan)
    assert len(router.reqs) == 1, "planning asked once; estimating asked nothing"
    assert [one.provider for one in estimate.candidates] == list(plan.providers["search"]) == ["tavily", "exa"]
    assert estimate.planning_usd == 0.0 and estimate.expected_usd == TAVILY


def test_a_plan_is_priced_on_its_own_params() -> None:
    plan = Plan(prompt="q", tool="search", params={"query": "q", "max_results": 999}, providers={"search": ["exa"]})
    assert WebRouter(provider_config=CHAIN).estimate(plan).unpriced == ("search:exa",)


def test_a_plans_order_is_held_to_the_hooks_and_the_budget() -> None:
    order = ["parallel", "exa", "tavily", "tavily"]  # parallel is not configured: run() skips it
    plan = Plan(prompt="q", tool="search", params={"query": "q"}, providers={"search": order})
    wr = WebRouter(provider_config=CHAIN)
    with attempt_hooks(admit=lambda attempt: attempt.provider != "tavily"):
        assert [one.provider for one in wr.estimate(plan).candidates] == ["exa"]
    assert [one.provider for one in wr.estimate(plan, budget=Budget(max_cost_usd=0.01)).candidates] == ["tavily"]


def test_a_shared_budget_in_force_caps_the_estimate() -> None:
    with SharedBudget(Budget(max_cost_usd=0.01)):
        estimate = WebRouter(provider_config=CHAIN).estimate(SearchRequest(query="q"))
    assert [one.provider for one in estimate.candidates] == ["tavily"]


def test_a_plan_with_no_order_is_priced_over_autos() -> None:
    plan = Plan(prompt="q", tool="search", params={"query": "q"})
    estimate = WebRouter(provider_config=CHAIN, router=Shown(route_tools=("search",))).estimate(plan)
    assert [one.provider for one in estimate.candidates] == ["exa", "tavily"] and estimate.planning_usd == 0.0


def test_the_estimate_and_the_charge_share_one_price_version() -> None:
    wr, results = WebRouter(provider_config=CHAIN), list[AttemptResult]()
    estimate = wr.estimate(SearchRequest(query="q"))
    with attempt_hooks(on_result=results.append):
        wr.search("q")
    assert [(r.charged_usd, r.price_version) for r in results] == [(estimate.expected_usd, estimate.price_version)]


@pytest.mark.parametrize(("declared", "planning"), [(0.02, 0.02), (0, 0.0), (None, None)])
def test_a_routed_call_prices_the_routers_decision_apart(declared: float | None, planning: float | None) -> None:
    attrs = {"route_tools": ("search",)} | ({} if declared is None else {"decision_cost_usd": declared})
    router = Shown(**attrs)
    estimate = WebRouter(provider_config=CHAIN, router=router).estimate(SearchRequest(query="q"))
    assert estimate.planning_usd == planning and router.reqs == []
    costs = {one.provider: one.est_cost_usd for one in estimate.candidates}
    assert costs == {"exa": EXA, "tavily": TAVILY}, "the decision is never part of the attempts' cost"
    assert estimate.routed and estimate.expected_usd is None, "the router picks the first attempt"
    assert estimate.router_may_set == ("max_results", "search_depth") and estimate.upper_bound_usd is None


def test_a_routed_call_with_nothing_to_run_asks_no_router() -> None:
    router = Shown(route_tools=("search",), decision_cost_usd=0.02)
    wr = WebRouter(provider_config=CHAIN, router=router)
    estimate = wr.estimate(SearchRequest(query="q"), budget=Budget(max_cost_usd=0.0))
    assert estimate.candidates == () and estimate.planning_usd == 0.0 and estimate.router_may_set == ()


def test_a_routed_call_left_only_vendor_modes_still_asks_the_router() -> None:
    router = Shown(route_tools=("search",), route_modes=True, decision_cost_usd=0.02)
    wr = WebRouter(provider_config=CHAIN, router=router)
    with attempt_hooks(admit=lambda attempt: attempt.provider != "tavily"):
        estimate = wr.estimate(SearchRequest(query="q"), budget=Budget(max_cost_usd=0.015))
    assert estimate.candidates and all(one.mode for one in estimate.candidates), "exa's default is over the cap"
    assert estimate.routed and estimate.planning_usd == 0.02 and router.reqs == []


def test_a_named_research_call_is_priced_at_the_effort_its_budget_maps(monkeypatch: pytest.MonkeyPatch) -> None:
    from web_router.routing import params
    from web_router.routing.params import EffortChoice

    monkeypatch.setenv("PARALLEL_API_KEY", "test-key")
    monkeypatch.setattr(params, "map_effort", lambda *_, **__: EffortChoice(effort="low", source="budget", reason="r"))
    budget, request = Budget(time_limit_s=600.0), ResearchRequest(query="q")
    estimate = WebRouter().estimate(request, provider="parallel", budget=budget)
    assert (
        estimate.expected_usd
        == prices.estimate("parallel", "research", "low")
        != prices.estimate("parallel", "research")
    )


def test_a_call_the_router_is_not_asked_about_plans_for_free() -> None:
    router = Shown(route_tools=("search",))  # declares no cost: unknown when asked
    estimate = WebRouter(provider_config=CHAIN, router=router).estimate(SearchRequest(query="q"), provider="exa")
    assert estimate.planning_usd == 0.0


def test_a_method_outside_the_routers_tools_plans_for_free() -> None:
    router = Shown(route_tools=("extract",), decision_cost_usd=0.02)
    estimate = WebRouter(provider_config=CHAIN, router=router).estimate(SearchRequest(query="q"))
    assert estimate.planning_usd == 0.0 and not estimate.routed and estimate.router_may_set == ()


def test_the_built_in_preferred_router_decides_for_free() -> None:
    assert PreferredRouter.decision_cost_usd == 0.0
    with WebRouter(provider_config=CHAIN, router="preferred", router_config={"prefer": "cheap"}) as wr:
        assert wr._router is not None and wr._router.decision_cost_usd == 0.0


@pytest.mark.parametrize("bad", [-0.1, float("nan"), float("inf"), True, "0.1"])
def test_a_bad_decision_cost_is_refused(bad: object) -> None:
    with pytest.raises(ConfigurationError, match="decision_cost_usd"):
        WebRouter(router=Shown(decision_cost_usd=bad))


def test_anything_else_is_refused() -> None:
    with pytest.raises(InvalidParameterError):
        WebRouter().estimate(Attempt(tool="search", provider="exa", request=SearchRequest(query="q")))  # type: ignore[arg-type]


async def test_the_async_router_estimates_the_same() -> None:
    async with AsyncWebRouter(provider_config=CHAIN) as wr:
        estimate = wr.estimate(SearchRequest(query="q"))
    assert (
        estimate.upper_bound_usd == WebRouter(provider_config=CHAIN).estimate(SearchRequest(query="q")).upper_bound_usd
    )
