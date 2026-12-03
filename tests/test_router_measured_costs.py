"""A router's ``measured_costs``: what it measured for what the price list cannot price, used for its calls only."""

from __future__ import annotations

from typing import Any

import pytest

from web_router import AsyncWebRouter, Budget, RouteDecision, RouteRequest, WebRouter
from web_router.exceptions import ConfigurationError
from web_router.routing.attempts import Attempt
from web_router.routing.pricing import attempt_cost, measured_costs
from web_router.types import BrowseRequest, SearchRequest

BROWSE = Attempt(tool="browse", provider="browser-use", request=BrowseRequest(task="t"))
MEASURED = {("browse", "browser-use", None): 0.3}
PROMPT = "Open https://example.com and find the pricing page"


class Measuring:
    """A router that measured browse, and notes what each candidate it is shown costs."""

    def __init__(self, costs: Any = None) -> None:
        if costs is not None:
            self.measured_costs = costs
        self.shown: dict[str, float | None] = {}

    def route(self, req: RouteRequest) -> RouteDecision:
        self.shown = {c.id: c.est_cost_usd for c in req.candidates}
        return RouteDecision()


@pytest.fixture(autouse=True)
def _browse_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BROWSER_USE_API_KEY", "test-key")


def test_a_measured_cost_prices_only_what_the_list_cannot() -> None:
    listed = Attempt(tool="search", provider="exa", request=SearchRequest(query="q"))
    before = attempt_cost(listed)
    with measured_costs({**MEASURED, ("search", "exa", None): 99.0}):
        assert attempt_cost(BROWSE) == 0.3
        assert attempt_cost(listed) == before, "a list price always wins"
    assert attempt_cost(BROWSE) is None, "out of the block, nothing is measured"


def test_the_routers_measured_cost_prices_its_candidates() -> None:
    router = Measuring(MEASURED)
    WebRouter(router=router).plan(PROMPT, budget=Budget(max_cost_usd=1.0), tool="browse")
    assert router.shown["browse:browser-use"] == 0.3


def test_another_routers_pricing_is_unchanged() -> None:
    measuring, plain = Measuring(MEASURED), Measuring()
    WebRouter(router=measuring).plan(PROMPT, budget=Budget(max_cost_usd=1.0), tool="browse")
    WebRouter(router=plain).plan(PROMPT, budget=Budget(max_cost_usd=1.0), tool="browse")
    assert plain.shown.get("browse:browser-use") is None
    assert attempt_cost(BROWSE) is None


async def test_the_async_router_prices_with_it_too() -> None:
    router = Measuring(MEASURED)
    await AsyncWebRouter(router=router).plan(PROMPT, budget=Budget(max_cost_usd=1.0), tool="browse")
    assert router.shown["browse:browser-use"] == 0.3


@pytest.mark.parametrize(
    "costs",
    [
        [("browse", "browser-use", None)],
        {"browse": 0.3},
        {("browse", "browser-use"): 0.3},
        {("browse", "browser-use", None): -1.0},
        {("browse", "browser-use", None): True},
        {("browse", 1, None): 0.3},
    ],
)
def test_a_malformed_measured_costs_is_refused(costs: Any) -> None:
    with pytest.raises(ConfigurationError, match="measured_costs"):
        WebRouter(router=Measuring(costs))
