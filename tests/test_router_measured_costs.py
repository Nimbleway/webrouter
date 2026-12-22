"""A router's ``measured_costs``: what it measured for what the price list cannot price, used for its calls only."""

from __future__ import annotations

from time import monotonic
from typing import Any

import pytest

from web_router import AsyncWebRouter, Budget, BudgetExceededError, RouteDecision, RouteRequest, WebRouter
from web_router.exceptions import ConfigurationError, RouterError
from web_router.registry import get_browse_provider_class
from web_router.routing import submitted as module
from web_router.routing.attempts import Attempt
from web_router.routing.price_snapshot import PriceSnapshot
from web_router.routing.pricing import attempt_cost, measured_costs, measured_costs_in_force
from web_router.routing.submitted import answered_job
from web_router.types import BrowseRequest, BrowseResponse, SearchRequest
from web_router.types_browse import BrowseProgress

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


class Routes(Measuring):
    """A router asked about every method's own call, which notes its candidates' costs and then stops the call."""

    route_tools = ("browse",)

    def route(self, req: RouteRequest) -> RouteDecision:
        super().route(req)
        raise RuntimeError("stop before any backend runs")


TASK = "find the pricing page on https://example.com"


@pytest.mark.parametrize("provider", ["auto", "browser-use"])
def test_a_direct_call_the_router_is_not_asked_about_is_priced_from_the_list(provider: str) -> None:
    """``route_tools=()``, like ``data-driven``: a direct browse is not the router's call, so nothing prices it."""
    router = Measuring(MEASURED)
    router.route_tools = ()  # type: ignore[attr-defined]
    with pytest.raises(BudgetExceededError, match="price unknown"):
        WebRouter(router=router).browse(TASK, budget=Budget(max_cost_usd=1.0), provider=provider)


def test_a_direct_call_pinned_to_a_backend_is_priced_from_the_list() -> None:
    with pytest.raises(BudgetExceededError, match="price unknown"):
        WebRouter(router=Routes(MEASURED)).browse(TASK, budget=Budget(max_cost_usd=1.0), provider="browser-use")


def test_a_direct_call_the_router_routes_is_priced_with_its_measured_costs() -> None:
    router = Routes(MEASURED)
    with pytest.raises(RouterError):
        WebRouter(router=router, fail_on_router_error=True).browse(TASK, budget=Budget(max_cost_usd=1.0))
    assert router.shown["browse:browser-use"] == 0.3


@pytest.mark.parametrize("cost", [float("inf"), float("nan"), 10**400, 10**5000], ids=["inf", "nan", "e400", "e5000"])
def test_a_non_finite_measured_cost_is_refused(cost: float) -> None:
    with pytest.raises(ConfigurationError, match="measured_costs"):
        WebRouter(router=Measuring({("browse", "browser-use", None): cost}))


def test_a_direct_call_inside_another_routers_call_is_priced_from_the_list() -> None:
    with measured_costs(MEASURED), pytest.raises(BudgetExceededError, match="price unknown"):
        WebRouter().browse(TASK, budget=Budget(max_cost_usd=1.0), provider="browser-use")


def test_a_job_started_inside_another_routers_call_is_priced_from_the_list() -> None:
    wr, unknown = WebRouter(), pytest.raises(BudgetExceededError, match="price unknown")
    with measured_costs(MEASURED), wr.budget(Budget(max_cost_usd=1.0)), unknown:
        wr.submit_browse(TASK, provider="browser-use")


async def test_an_async_job_started_inside_another_routers_call_is_priced_from_the_list() -> None:
    wr = AsyncWebRouter()
    with measured_costs(MEASURED), pytest.raises(BudgetExceededError, match="price unknown"):
        async with wr.budget(Budget(max_cost_usd=1.0)):
            await wr.submit_browse(TASK, provider="browser-use")


@pytest.mark.parametrize("provider", ["auto", "browser-use"])
def test_a_job_is_never_priced_at_its_own_routers_measured_costs(provider: str) -> None:
    wr, unknown = WebRouter(router=Routes(MEASURED)), pytest.raises(BudgetExceededError, match="price unknown")
    with wr.budget(Budget(max_cost_usd=1.0)), unknown:
        wr.submit_browse(TASK, provider=provider)


@pytest.mark.parametrize("provider", ["auto", "browser-use"])
async def test_an_async_job_is_never_priced_at_its_own_routers_measured_costs(provider: str) -> None:
    wr = AsyncWebRouter(router=Routes(MEASURED))
    with pytest.raises(BudgetExceededError, match="price unknown"):
        async with wr.budget(Budget(max_cost_usd=1.0)):
            await wr.submit_browse(TASK, provider=provider)


def _answered_under_a_pollers_prices(costs: Any) -> float | None:
    job = type("Job", (), {"decision": None})()
    response = BrowseResponse(provider="browser-use", task=TASK)
    with measured_costs(MEASURED):
        answered = answered_job(
            response,
            job=job,
            tool="browse",
            request=BrowseRequest(task=TASK),
            started=monotonic(),
            router=None,
            costs=costs,
            snapshot=PriceSnapshot(),
        )
    return answered.cost_usd


def test_a_jobs_answer_is_priced_as_at_its_start_not_where_it_is_polled() -> None:
    assert _answered_under_a_pollers_prices({}) is None
    assert _answered_under_a_pollers_prices(MEASURED) == 0.3


@pytest.mark.parametrize("asynchronous", [False, True])
async def test_a_jobs_effort_is_chosen_with_no_routers_measured_costs(
    monkeypatch: pytest.MonkeyPatch, asynchronous: bool
) -> None:
    seen: list[Any] = []
    original = module.unrouted

    def spy(*args: Any) -> Any:
        seen.append(dict(measured_costs_in_force()))
        return original(*args)

    monkeypatch.setattr(module, "unrouted", spy)
    with measured_costs(MEASURED), pytest.raises(BudgetExceededError, match="price unknown"):
        if asynchronous:
            awr = AsyncWebRouter()
            async with awr.budget(Budget(max_cost_usd=1.0)):
                await awr.submit_browse(TASK, provider="browser-use")
        else:
            wr = WebRouter()
            with wr.budget(Budget(max_cost_usd=1.0)):
                wr.submit_browse(TASK, provider="browser-use")
    assert seen == [{}]


async def test_a_planned_job_starts_at_the_measured_price_its_plan_was_made_at(monkeypatch: pytest.MonkeyPatch) -> None:
    """web_run's start: a Browser Use plan that fits the cap at the router's measured price starts, not refused."""
    provider = get_browse_provider_class("browser-use")

    async def started(self: Any, request: Any) -> BrowseProgress:
        return BrowseProgress(job_id="j", state="running")

    async def running(self: Any, request: Any, job_id: str) -> BrowseProgress:
        return BrowseProgress(job_id=job_id, state="running")

    monkeypatch.setattr(provider, "_abegin", started)
    monkeypatch.setattr(provider, "_afetch", running)
    wr, budget = AsyncWebRouter(router=Measuring(MEASURED)), Budget(max_cost_usd=1.0)
    plan = await wr.plan(PROMPT, budget=budget, tool="browse")
    assert plan.providers["browse"][0] == "browser-use"
    job, response, _ = await wr.submit_planned(plan, budget, 0.0)
    assert response is None and job.job_id.startswith("browser-use")
