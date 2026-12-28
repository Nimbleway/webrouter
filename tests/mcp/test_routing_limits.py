"""The MCP budget's edges: what a browser costs, the clock, what the connection spent, and bad limits.

As in :mod:`tests.mcp.test_routing_tools`, over the fake members with the test's own prices.
"""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest

from tests.conftest import FakeBrowserProvider
from tests.mcp.conftest import URL, Table, data_driven, ok_on, outcome, routed
from web_router import RouteDecision, RouteRequest, prices
from web_router.constants_budget import SKIP_OVER_COST, SKIP_PRICE_UNKNOWN, SKIP_ROUTE_REFUSED
from web_router.constants_data_driven import DATA_DRIVEN_ROUTER_NAME
from web_router.constants_mcp import ENV_MCP_ROUTER, MCP_TOOL_BUDGET_START, MCP_TOOL_BUDGET_STATUS, MCP_TOOL_WEB_RUN
from web_router.constants_mcp_context import (
    ENV_MCP_TOOLS,
    MCP_MSG_NOTHING_FITS,
    MCP_MSG_PRICE_UNKNOWN,
    MCP_MSG_READ_OVER_BUDGET,
)
from web_router.exceptions_budget import BudgetExceededError
from web_router.mcp.budget import ConnectionBudget, browser_charged, charged, wait_left
from web_router.mcp.routing_config import McpRouting
from web_router.mcp.tools import WebRouterTools
from web_router.providers._deadline import current_deadline
from web_router.providers.auto_browser import AutoBrowserProvider
from web_router.registry import register_browser_provider, unregister_browser_provider
from web_router.routing import Budget
from web_router.routing.attempts import Attempt
from web_router.routing.pool import chain_in_force
from web_router.routing.pricing import attempt_cost
from web_router.types import BrowserRequest

ANY = object()
"""Any router: the connection's budget has no owner, so it holds every router's calls."""


# -- budget_start and web_run refuse what is not a limit ----------------------------


@pytest.mark.parametrize("bad", [math.inf, -1, 0, 0.0, "1", True])
async def test_budget_start_takes_only_finite_positive_numbers(bad: object) -> None:
    failed, message = await outcome(routed(), MCP_TOOL_BUDGET_START, max_cost_usd=bad, time_limit_s=10)
    assert failed and f"{MCP_TOOL_BUDGET_START}: `max_cost_usd` must be a positive number" in message


async def test_web_run_refuses_a_cap_that_is_not_finite(members: list[str]) -> None:
    failed, message = await outcome(routed(), MCP_TOOL_WEB_RUN, prompt="q", max_cost_usd=math.inf)
    assert failed and "max_cost_usd" in message and members == []


# -- a budget that fits no page reader, or nothing at all --------------------------------


@pytest.fixture
def free_search(monkeypatch: pytest.MonkeyPatch) -> None:
    """``first`` searches for free; every other method, and every other member, costs a cent."""

    def price(provider: str, method: str, mode: str | None = None) -> SimpleNamespace:
        cost = 0.0 if (provider, method) == ("first", "search") else 0.01
        return SimpleNamespace(unit="per_1k", default=False, estimate_usd=cost, estimate_is_floor=False, mode=mode)

    monkeypatch.setattr(prices, "price", price)
    monkeypatch.setattr(prices, "estimate_latency", lambda *args, **kwargs: None)


def _spending(max_cost_usd: float) -> WebRouterTools:
    return routed(Budget(max_cost_usd=max_cost_usd), **{ENV_MCP_ROUTER: DATA_DRIVEN_ROUTER_NAME})


@pytest.mark.usefixtures("free_search")
async def test_a_page_read_no_reader_fits_is_refused_and_never_searched(members: list[str]) -> None:
    failed, message = await outcome(_spending(0.001), MCP_TOOL_WEB_RUN, prompt=f"read {URL}")
    assert (failed, message, members) == (True, MCP_MSG_READ_OVER_BUDGET, [])


@pytest.mark.usefixtures("free_search")
async def test_a_dry_run_says_why_an_unaffordable_page_read_would_not_run(members: list[str]) -> None:
    plan = await ok_on(_spending(0.001), MCP_TOOL_WEB_RUN, prompt=f"read {URL}", dry_run=True)
    assert plan["not_served"] == MCP_MSG_READ_OVER_BUDGET and members == []


@pytest.mark.usefixtures("free_search")
async def test_a_search_that_is_still_free_runs_once_the_money_is_spent(members: list[str]) -> None:
    tools = _spending(0.015)
    read = await ok_on(tools, MCP_TOOL_WEB_RUN, prompt=f"read {URL}")
    searched = await ok_on(tools, MCP_TOOL_WEB_RUN, prompt="latest on solar")
    assert (read["tool"], searched["tool"], members) == ("extract", "search", ["first", "first"])


async def test_web_run_reads_the_page_with_a_reader_that_still_fits(members: list[str], priced: Table) -> None:
    priced.update(first=0.04, second=0.01, third=0.04)
    shaped = await ok_on(data_driven(), MCP_TOOL_WEB_RUN, prompt=f"read {URL}", max_cost_usd=0.02)
    assert shaped["tool"] == "extract" and members == ["second"]


@pytest.mark.parametrize("prompt", [f"read {URL}", "latest on solar"])
async def test_a_budget_nothing_fits_says_to_answer_now(members: list[str], priced: Table, prompt: str) -> None:
    priced.update(first=0.04, second=0.01, third=0.01)
    failed, message = await outcome(_spending(0.001), MCP_TOOL_WEB_RUN, prompt=prompt)
    assert (failed, message, members) == (True, MCP_MSG_NOTHING_FITS, [])


async def test_a_budget_with_no_time_left_says_to_answer_now(members: list[str], priced: Table) -> None:
    priced.update(first=0.0)
    tools = routed(Budget(time_limit_s=0.001), **{ENV_MCP_ROUTER: DATA_DRIVEN_ROUTER_NAME})
    await asyncio.sleep(0.01)
    failed, message = await outcome(tools, MCP_TOOL_WEB_RUN, prompt="latest on solar")
    assert (failed, message, members) == (True, MCP_MSG_NOTHING_FITS, [])


# -- what the router asked for, and why it cannot run ------------------------------------


def route_to_extract(req: RouteRequest) -> RouteDecision:
    return RouteDecision(tools=["extract"])


def route_to_search(req: RouteRequest) -> RouteDecision:
    return RouteDecision(tools=["search"])


def _asking(router: str, max_cost_usd: float) -> WebRouterTools:
    return routed(Budget(max_cost_usd=max_cost_usd), **{ENV_MCP_ROUTER: f"{__name__}:{router}"})


Costs = dict[tuple[str, str], float | None]


@pytest.fixture
def costs(monkeypatch: pytest.MonkeyPatch) -> Costs:
    """The price of each (method, member) a test sets, ``None`` for unknown; every other one costs a cent."""
    table: Costs = {}

    def price(provider: str, method: str, mode: str | None = None) -> SimpleNamespace | None:
        cost = table.get((method, provider), 0.01)
        if cost is None:
            return None
        return SimpleNamespace(unit="per_1k", default=False, estimate_usd=cost, estimate_is_floor=False, mode=mode)

    monkeypatch.setattr(prices, "price", price)
    monkeypatch.setattr(prices, "estimate_latency", lambda *args, **kwargs: None)
    return table


@pytest.fixture
def dear_readers(monkeypatch: pytest.MonkeyPatch, no_keys: None) -> None:
    """One key, for a backend the data-driven router has measured, and every page reader at a dollar a call."""
    monkeypatch.setenv("PARALLEL_API_KEY", "fake")
    listed = prices.price

    def price(provider: str, method: str, mode: str | None = None) -> Any:
        if method != "extract":
            return listed(provider, method, mode)
        row = {"unit": "per_1k", "default": False, "estimate_usd": 1.0, "estimate_is_floor": False, "mode": mode}
        return SimpleNamespace(**row, latency_p50_s=None)

    monkeypatch.setattr(prices, "price", price)


@pytest.mark.usefixtures("dear_readers")
@pytest.mark.parametrize(
    ("prompt", "instead"), [(f"read {URL}", "search"), (f"get all these pages {URL} {URL}/2", "research")]
)
async def test_a_page_read_no_reader_fits_never_becomes_a_measured_search_or_research(
    prompt: str, instead: str
) -> None:
    routing = McpRouting.from_environ({ENV_MCP_ROUTER: DATA_DRIVEN_ROUTER_NAME})
    routing = McpRouting(router=routing.router, router_name=routing.router_name, ceiling=Budget(max_cost_usd=0.5))
    plan = await ok_on(WebRouterTools(routing.build(), routing=routing), MCP_TOOL_WEB_RUN, prompt=prompt, dry_run=True)
    assert plan["tool"] == instead and plan["providers"][instead], "it fits the budget and would have run"
    assert plan["not_served"] == MCP_MSG_READ_OVER_BUDGET


@pytest.mark.parametrize("one_reader_fits", [True, False])
async def test_extract_chosen_with_no_page_to_read_still_searches(
    members: list[str], costs: Costs, one_reader_fits: bool
) -> None:
    costs["search", "first"] = 0.0
    if one_reader_fits:
        costs["extract", "first"] = 0.0
    shaped = await ok_on(_asking("route_to_extract", 0.001), MCP_TOOL_WEB_RUN, prompt="latest on solar")
    assert shaped["tool"] == "search" and members == ["first"]


async def test_an_address_the_rules_refuse_is_never_blamed_on_the_budget(members: list[str], costs: Costs) -> None:
    costs["search", "first"] = 0.0
    tools = _asking("route_to_extract", 0.001)
    shaped = await ok_on(tools, MCP_TOOL_WEB_RUN, prompt="read http://127.0.0.1/report")
    assert shaped["tool"] == "search" and members == ["first"]
    for prompt in (f"http://127.0.0.1/report and {URL}", "https://user@8.8.8.8/private and https://8.8.8.8/public"):
        failed, message = await outcome(tools, MCP_TOOL_WEB_RUN, prompt=f"read {prompt}")
        assert (failed, message, members) == (True, MCP_MSG_READ_OVER_BUDGET, ["first"]), prompt


async def test_a_spent_budget_is_the_reason_where_search_is_not_served(
    members: list[str], costs: Costs, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ENV_MCP_TOOLS, "web_run,extract")
    failed, message = await outcome(_asking("route_to_extract", 0.001), MCP_TOOL_WEB_RUN, prompt=f"read {URL}")
    assert (failed, message, members) == (True, MCP_MSG_NOTHING_FITS, [])


async def test_one_sentence_when_only_the_planned_method_is_over_budget(members: list[str], costs: Costs) -> None:
    costs["extract", "first"] = 0.0
    tools = _asking("route_to_search", 0.001)
    failed, message = await outcome(tools, MCP_TOOL_WEB_RUN, prompt="latest on solar")
    assert (failed, message, members) == (True, MCP_MSG_NOTHING_FITS, [])
    plan = await ok_on(tools, MCP_TOOL_WEB_RUN, prompt="latest on solar", dry_run=True)
    assert plan["not_served"] == MCP_MSG_NOTHING_FITS


@pytest.mark.parametrize(
    ("method", "prompt", "router"),
    [("extract", f"read {URL}", "route_to_extract"), ("search", "latest on solar", "route_to_search")],
)
async def test_a_refusal_for_an_unknown_price_never_blames_the_money_left(
    members: list[str], costs: Costs, method: str, prompt: str, router: str
) -> None:
    costs.update({(method, member): None for member in ("first", "second", "third")})
    failed, message = await outcome(_asking(router, 5.0), MCP_TOOL_WEB_RUN, prompt=prompt)
    assert (failed, message, members) == (True, MCP_MSG_PRICE_UNKNOWN, [])
    costs[method, "second"] = 6.0
    _, message = await outcome(_asking(router, 5.0), MCP_TOOL_WEB_RUN, prompt=prompt)
    assert "a higher max_cost_usd does not help" not in message.lower(), "one of them has a price to raise it to"


@pytest.mark.parametrize(
    ("reason", "says"),
    [
        (SKIP_OVER_COST.format(cost="$0.01", left="$0"), MCP_MSG_NOTHING_FITS),
        (SKIP_PRICE_UNKNOWN, MCP_MSG_PRICE_UNKNOWN),
        (SKIP_ROUTE_REFUSED, "Nothing fits the budget: search:first skipped: refused by the call's route."),
    ],
)
async def test_a_budget_spent_between_the_plan_and_the_call_reads_the_same(
    members: list[str], costs: Costs, monkeypatch: pytest.MonkeyPatch, reason: str, says: str
) -> None:
    async def refused(*args: Any, **kwargs: Any) -> None:
        raise BudgetExceededError({"search:first": reason})

    tools = _asking("route_to_search", 1.0)
    monkeypatch.setattr(tools.router, "run", refused)
    failed, message = await outcome(tools, MCP_TOOL_WEB_RUN, prompt="latest on solar")
    assert (failed, message, members) == (True, says, [])


# -- what a browser costs ------------------------------------------------------------


def _browser(**options: Any) -> float | None:
    return attempt_cost(Attempt(tool="open_browser", provider="cheap", request=BrowserRequest(**options)))  # type: ignore[arg-type]


def test_a_browser_is_charged_whole_minutes(priced: Table) -> None:
    priced.update(cheap=0.01)
    assert _browser(timeout=61) == pytest.approx(0.02), "61 seconds bill two minutes"
    assert _browser(timeout=120, headless=True, idle_timeout=30) == pytest.approx(0.02)


@pytest.mark.parametrize(
    "extra", [{"proxy_country": "us"}, {"stealth": "low"}, {"solve_captchas": True}, {"solve_captchas": False}]
)
def test_a_browser_option_that_can_bill_apart_makes_the_price_unknown(priced: Table, extra: dict[str, Any]) -> None:
    priced.update(cheap=0.01, local=0.0)
    assert _browser(timeout=60, **extra) is None
    free = Attempt(tool="open_browser", provider="local", request=BrowserRequest(timeout=60, **extra))  # type: ignore[arg-type]
    bills_apart = extra.get("solve_captchas")
    assert attempt_cost(free) == (None if bills_apart else 0.0), "a free browser's CAPTCHA solver still bills"


def test_a_browser_with_a_charge_per_session_on_top_is_a_floor_and_unknown_under_a_cap() -> None:
    row = prices.price("anchor", "open_browser")
    assert row is not None and row.estimate_is_floor, "its note names a charge per browser created"
    attempt = Attempt(tool="open_browser", provider="anchor", request=BrowserRequest(timeout=60))  # type: ignore[arg-type]
    assert attempt_cost(attempt) is None


@pytest.fixture
def browsers() -> Iterator[None]:
    """``unpriced``, which maps no ``headless``, and ``cheap``, which maps everything."""

    class Unpriced(FakeBrowserProvider):
        name = "unpriced"
        supported_parameters = FakeBrowserProvider.supported_parameters - {"headless"}

    class Cheap(FakeBrowserProvider):
        name = "cheap"

    register_browser_provider("unpriced", Unpriced)
    register_browser_provider("cheap", Cheap)
    yield
    unregister_browser_provider("unpriced")
    unregister_browser_provider("cheap")


@pytest.mark.usefixtures("browsers")
def test_a_browser_open_prices_only_the_members_that_can_serve_it(priced: Table) -> None:
    priced.update(cheap=0.01)
    auto = AutoBrowserProvider(chain=(("unpriced", {}), ("cheap", {})))
    router: Any = SimpleNamespace(get_browser_provider=lambda name: auto)
    budget = ConnectionBudget(Budget(max_cost_usd=1.0))
    with budget.bound(), browser_charged(router, {"headless": True, "timeout": 60}):
        assert budget.status()["reserved_usd"] == pytest.approx(0.01)
    with budget.bound(), pytest.raises(BudgetExceededError) as refused, browser_charged(router, {"timeout": 60}):
        pass
    assert refused.value.skipped == {"open_browser:unpriced": SKIP_PRICE_UNKNOWN}, "both may open it"


@pytest.mark.usefixtures("browsers")
def test_a_captcha_solve_is_refused_under_a_cap_before_a_browser_opens(priced: Table) -> None:
    priced.update(cheap=0.0)
    router: Any = SimpleNamespace(get_browser_provider=lambda name: AutoBrowserProvider(chain=(("cheap", {}),)))
    budget = ConnectionBudget(Budget(max_cost_usd=1.0))
    options = {"timeout": 60, "solve_captchas": True}
    with budget.bound(), pytest.raises(BudgetExceededError) as refused, browser_charged(router, options):
        pytest.fail("the open ran")
    assert refused.value.skipped == {"open_browser:cheap": SKIP_PRICE_UNKNOWN}


# -- the clock around a call and a job's wait ----------------------------------------


def test_a_charged_call_runs_on_the_shared_clock(priced: Table) -> None:
    priced.update(cheap=0.0)
    budget = ConnectionBudget(Budget(time_limit_s=30))
    with budget.bound(), charged("live_data", ["cheap"], BrowserRequest(), ANY):
        deadline, chain = current_deadline(), chain_in_force(ANY)
        assert deadline is not None and chain is not None and deadline.at == chain.expires_at()


def test_a_job_tool_waits_no_longer_than_the_budget_has_left() -> None:
    assert wait_left(25.0) == 25.0, "no budget, the tool's own wait"
    budget = ConnectionBudget(Budget(time_limit_s=2))
    with budget.bound():
        assert wait_left(25.0) <= 2.0
        assert wait_left(1.0) == 1.0


# -- what the connection spent --------------------------------------------------------


async def test_budget_status_keeps_what_the_connection_spent_across_tasks(members: list[str], priced: Table) -> None:
    priced.update(first=0.04)
    for tools in (routed(), routed(Budget(max_cost_usd=1.0))):
        await ok_on(tools, MCP_TOOL_BUDGET_START, max_cost_usd=0.5, time_limit_s=60)
        await ok_on(tools, "search", query="q", provider="first")
        await ok_on(tools, MCP_TOOL_BUDGET_START, max_cost_usd=0.5, time_limit_s=60)
        await ok_on(tools, "search", query="q", provider="first")
        status = (await ok_on(tools, MCP_TOOL_BUDGET_STATUS))["budget"]
        assert status["spent_usd"] == 0.04 and status["connection"]["spent_usd"] == 0.08


async def test_a_task_opened_after_the_ceiling_ran_out_reports_no_time_not_negative_time() -> None:
    tools = routed(Budget(time_limit_s=0.01))
    time.sleep(0.05)
    status = (await ok_on(tools, MCP_TOOL_BUDGET_START, max_cost_usd=1.0, time_limit_s=60))["budget"]
    assert (status["time_limit_s"], status["time_left_s"]) == (0.0, 0.0)


async def route_slowly(req: RouteRequest) -> RouteDecision:
    """An operator's router that takes longer than the call's own time limit to answer."""
    await asyncio.sleep(0.3)
    return RouteDecision(tools=["search"])


route_slowly.timeout_s = 5.0  # type: ignore[attr-defined]


async def test_web_runs_time_limit_covers_its_planning(members: list[str]) -> None:
    tools = routed(**{ENV_MCP_ROUTER: f"{__name__}:route_slowly"})
    failed, message = await outcome(tools, MCP_TOOL_WEB_RUN, prompt="q", time_limit_s=0.2)
    assert (failed, message, members) == (True, MCP_MSG_NOTHING_FITS, []), "the time went on planning: none is left"
