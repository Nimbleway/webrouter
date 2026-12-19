"""``estimate()`` follows the call's own candidates: a plan's order over ``auto``'s members, and a routed call's
vendor modes, as the router would be shown them.

Offline: Exa and Tavily are keyed with fake keys and replaced (:mod:`tests.attempts_helpers`); nothing is sent.
"""

from __future__ import annotations

import pytest

from tests.attempts_helpers import CHAIN, fake_backends
from tests.candidates_helpers import Shown
from web_router import Budget, Plan, SearchRequest, WebRouter
from web_router.routing import attempt_hooks


@pytest.fixture(autouse=True)
def _backends(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_backends(monkeypatch)


def test_a_plans_order_is_priced_over_the_members_auto_runs() -> None:
    plan = Plan(
        prompt="q", tool="search", params={"query": "q"}, providers={"search": ["parallel", "tavily", "tavily"]}
    )
    estimate = WebRouter(provider_config=CHAIN).estimate(plan)
    assert [one.provider for one in estimate.candidates] == ["tavily"], "parallel is not configured: run() skips it"


def test_a_routed_call_left_only_vendor_modes_still_asks_the_router() -> None:
    router = Shown(route_tools=("search",), route_modes=True, decision_cost_usd=0.02)
    wr = WebRouter(provider_config=CHAIN, router=router)
    with attempt_hooks(admit=lambda attempt: attempt.provider != "tavily"):
        estimate = wr.estimate(SearchRequest(query="q"), budget=Budget(max_cost_usd=0.015))
    assert estimate.candidates and all(one.mode for one in estimate.candidates), "exa's default is over the cap"
    assert estimate.routed and estimate.planning_usd == 0.02 and router.reqs == []


def test_a_call_no_router_is_asked_about_is_not_routed() -> None:
    estimate = WebRouter(provider_config=CHAIN).estimate(SearchRequest(query="q"))
    assert not estimate.routed and estimate.router_may_set == ()
