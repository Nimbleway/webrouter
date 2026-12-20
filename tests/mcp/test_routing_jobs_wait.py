"""Measured jobs that outlast the web_run wait and how their costs are recorded."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator

import pytest

from tests.conftest import FakeBrowseProvider, FakeResearchProvider
from tests.mcp.conftest import CONFIG, Table, ok_on, outcome
from tests.mcp.routing_job_helpers import as_research_members, researching, route_to_research
from tests.mcp.routing_job_helpers import slow_research as slow_research
from tests.routing_helpers import MEMBERS
from tests.spend_helpers import Kept
from web_router import RouteDecision, RouteRequest, prices
from web_router.constants_cost import COST_REPORTED
from web_router.constants_mcp import ENV_MCP_ROUTER, MCP_TOOL_BUDGET_START, MCP_TOOL_BUDGET_STATUS, MCP_TOOL_WEB_RUN
from web_router.constants_mcp_env import MCP_DECISION_BRIEF_FIELDS
from web_router.constants_spend import OUTCOME_FAILED
from web_router.exceptions import ProviderError
from web_router.mcp.routing_config import McpRouting
from web_router.mcp.tools import WebRouterTools
from web_router.registry import (
    register_browse_provider,
    unregister_browse_provider,
)
from web_router.types import BrowseProgress, BrowseRequest, ResearchProgress, ResearchRequest

# -- a measured run longer than the wait still starts --------------------------------------


def route_to_browse(req: RouteRequest) -> RouteDecision:
    """An operator's router that always hands the prompt to a browse agent."""
    return RouteDecision(tools=["browse"], reason="operator")


class _SlowBrowse(FakeBrowseProvider):
    polls_before_done = 10**6


@pytest.fixture
def slow_browse() -> Iterator[None]:
    for name in MEMBERS:
        register_browse_provider(name, type(f"_SlowBrowse_{name}", (_SlowBrowse,), {"name": name}))
    yield
    for name in MEMBERS:
        unregister_browse_provider(name)


@pytest.fixture
def three_minute_p90(monkeypatch: pytest.MonkeyPatch) -> None:
    """Research and browse members measured at a 180 s p90, as real ones are: far over the tool's wait."""

    def latency(provider: str, method: str, mode: str | None = None) -> tuple[float, float] | None:
        return (180.0, 180.0) if method in ("research", "browse") else None

    monkeypatch.setattr(prices, "estimate_latency", latency)


@pytest.mark.usefixtures("slow_research", "slow_browse", "three_minute_p90")
@pytest.mark.parametrize(("router", "tool"), [(route_to_research, "research"), (route_to_browse, "browse")])
async def test_web_run_starts_a_job_whose_p90_fits_its_time_limit_but_not_the_wait(
    router: Callable[[RouteRequest], RouteDecision], tool: str
) -> None:
    routing = McpRouting.from_environ({ENV_MCP_ROUTER: f"{router.__module__}:{router.__name__}"})
    tools = WebRouterTools(routing.build(provider_config=CONFIG), routing=routing, research_wait=0.2, browse_wait=0.2)
    pending = await asyncio.wait_for(ok_on(tools, MCP_TOOL_WEB_RUN, prompt="q", time_limit_s=300), 5)
    assert pending["tool"] == tool and pending["state"] == "running", "the wait sets when to hand back, not what fits"
    assert tools.store.get(pending["handle"]).job is not None, "the started run is polled by its handle"


@pytest.mark.usefixtures("members", "slow_research", "three_minute_p90", "full_decision")
async def test_web_run_still_drops_a_job_whose_p90_is_over_its_time_limit() -> None:
    shaped = await ok_on(researching(research_wait=0.2), MCP_TOOL_WEB_RUN, prompt="q", time_limit_s=100)
    assert shaped["tool"] == "search", "the call's own time limit still holds: research dropped, so it searches"
    assert shaped["decision"]["dropped"]["research:first"] == "p90 latency 180s, over the 100s left"


# -- a run that finishes inside the wait is settled and logged as run() settles it ---------


class _Reported(FakeResearchProvider):
    """A run that answers inside the wait and reports what it cost: $0.01, below its $0.04 list price."""

    def _progress(self, request: ResearchRequest) -> ResearchProgress:
        progress = super()._progress(request)
        if progress.response is None:
            return progress
        reported = {"cost_usd": 0.01, "cost_source": COST_REPORTED}
        return progress.model_copy(update={"response": progress.response.model_copy(update=reported)})


@pytest.fixture
def reported_research() -> Iterator[None]:
    yield from as_research_members(_Reported)


@pytest.mark.usefixtures("reported_research")
async def test_web_run_charges_a_run_that_finishes_inside_the_wait_what_it_reported(priced: Table) -> None:
    priced.update(first=0.04)
    tools = researching(research_wait=5)
    await ok_on(tools, MCP_TOOL_BUDGET_START, max_cost_usd=1.0, time_limit_s=300)
    shaped = await ok_on(tools, MCP_TOOL_WEB_RUN, prompt="q")
    status = (await ok_on(tools, MCP_TOOL_BUDGET_STATUS))["budget"]
    assert shaped["tool"] == "research" and (status["spent_usd"], status["reserved_usd"]) == (0.01, 0.0)


@pytest.mark.usefixtures("reported_research")
async def test_a_pending_job_handle_carries_the_brief_decision(priced: Table, monkeypatch: pytest.MonkeyPatch) -> None:
    priced.update(first=0.04)
    monkeypatch.setattr(_Reported, "polls_before_done", 2)
    pending = await ok_on(researching(research_wait=0.0), MCP_TOOL_WEB_RUN, prompt="q")
    assert pending["state"] == "running"
    assert set(pending["decision"]) <= MCP_DECISION_BRIEF_FIELDS and "decision_id" in pending["decision"]


@pytest.mark.usefixtures("reported_research", "full_decision")
async def test_web_run_pending_handle_carries_the_charge_and_logs_one_answer(
    priced: Table, monkeypatch: pytest.MonkeyPatch
) -> None:
    priced.update(first=0.04)
    monkeypatch.setattr(_Reported, "polls_before_done", 2)
    tools = researching(research_wait=0.0)
    sink = Kept()
    tools.router.log_spend(sink)
    await ok_on(tools, MCP_TOOL_BUDGET_START, max_cost_usd=1.0, time_limit_s=300)

    pending = await ok_on(tools, MCP_TOOL_WEB_RUN, prompt="q")

    assert pending["state"] == "running"
    assert pending["decision"]["estimated_cost_usd"] == 0.04
    assert sink.entries == []

    tools.research_wait = 5.0
    answer = await ok_on(tools, "research_status", handle=pending["handle"])
    assert answer["state"] == "completed"
    await ok_on(tools, "research_status", handle=pending["handle"])

    status = (await ok_on(tools, MCP_TOOL_BUDGET_STATUS))["budget"]
    assert (status["spent_usd"], status["reserved_usd"]) == (0.01, 0.0)
    (entry,) = sink.entries
    assert entry.method == "research" and entry.outcome == "answered"
    assert entry.decision_id == pending["decision"]["decision_id"]
    assert (entry.call_estimate_usd, entry.cost_usd, entry.cost_source) == (0.04, 0.01, COST_REPORTED)


class _BilledHigh(FakeBrowseProvider):
    """A browse run still going at the end of the wait that then reports $0.09, over its $0.04 price."""

    polls_before_done = 2

    def _progress(self, request: BrowseRequest) -> BrowseProgress:
        progress = super()._progress(request)
        if progress.response is None:
            return progress
        reported = {"cost_usd": 0.09, "cost_source": COST_REPORTED}
        return progress.model_copy(update={"response": progress.response.model_copy(update=reported)})


@pytest.fixture
def billed_high_browse() -> Iterator[None]:
    for name in MEMBERS:
        register_browse_provider(name, type(f"_BilledHigh_{name}", (_BilledHigh,), {"name": name}))
    yield
    for name in MEMBERS:
        unregister_browse_provider(name)


@pytest.mark.usefixtures("billed_high_browse")
async def test_a_planned_browse_answered_after_the_wait_spends_its_higher_reported_cost(priced: Table) -> None:
    priced.update(first=0.04)
    routing = McpRouting.from_environ({ENV_MCP_ROUTER: f"{__name__}:route_to_browse"})
    tools = WebRouterTools(routing.build(provider_config=CONFIG), routing=routing, browse_wait=0.0)
    await ok_on(tools, MCP_TOOL_BUDGET_START, max_cost_usd=1.0, time_limit_s=300)

    pending = await ok_on(tools, MCP_TOOL_WEB_RUN, prompt="q")
    assert (pending["tool"], pending["state"]) == ("browse", "running")
    assert (await ok_on(tools, MCP_TOOL_BUDGET_STATUS))["budget"]["spent_usd"] == 0.04

    tools.browse_wait = 5.0
    assert (await ok_on(tools, "browse_status", handle=pending["handle"]))["state"] == "completed"
    await ok_on(tools, "browse_status", handle=pending["handle"])

    status = (await ok_on(tools, MCP_TOOL_BUDGET_STATUS))["budget"]
    assert (status["spent_usd"], status["reserved_usd"]) == (0.09, 0.0)


class _FailsToStart(FakeResearchProvider):
    def _start(self, request: ResearchRequest) -> ResearchProgress:
        raise ProviderError(self.name, "upstream broke after taking the run")


@pytest.fixture
def fails_to_start() -> Iterator[None]:
    yield from as_research_members(_FailsToStart)


@pytest.mark.usefixtures("fails_to_start")
async def test_web_run_logs_a_job_start_that_failed_after_it_may_have_billed() -> None:
    tools = researching(research_wait=5)
    sink = Kept()
    tools.router.log_spend(sink)
    failed, _ = await outcome(tools, MCP_TOOL_WEB_RUN, prompt="q")
    assert failed and sink.entries, "a start that raised after it may have billed is logged, as run() logs one"
    assert {(entry.method, entry.outcome) for entry in sink.entries} == {("research", OUTCOME_FAILED)}
