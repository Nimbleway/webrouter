"""web_run on a job, and a job's start under a budget: the handle it hands back, the wait it reports, the effort.

As in :mod:`tests.mcp.test_routing_tools`, over the fake members with the test's own prices.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Iterator
from typing import Any, ClassVar

import pytest

from tests.conftest import FakeBrowseProvider, FakeResearchProvider
from tests.mcp.conftest import CONFIG, Table, ok_on, outcome
from tests.routing_helpers import MEMBERS
from web_router import AsyncWebRouter, RouteDecision, RouteRequest, WebRouter, prices
from web_router.constants_cost import COST_REPORTED
from web_router.constants_mcp import ENV_MCP_ROUTER, MCP_TOOL_BUDGET_START, MCP_TOOL_BUDGET_STATUS, MCP_TOOL_WEB_RUN
from web_router.constants_spend import OUTCOME_FAILED
from web_router.exceptions import DeadlineExceededError, ProviderError
from web_router.mcp.routing_config import McpRouting
from web_router.mcp.tools import WebRouterTools
from web_router.registry import (
    register_browse_provider,
    register_research_provider,
    unregister_browse_provider,
    unregister_research_provider,
)
from web_router.routing import Budget
from web_router.spend import SpendEntry
from web_router.types import ResearchProgress, ResearchRequest


def route_to_research(req: RouteRequest) -> RouteDecision:
    """An operator's router that always researches."""
    return RouteDecision(tools=["research"], reason="operator")


def _researching(**options: Any) -> WebRouterTools:
    """A session whose ``web_run`` always researches, over the fake members."""
    routing = McpRouting.from_environ({ENV_MCP_ROUTER: f"{__name__}:route_to_research"})
    return WebRouterTools(routing.build(provider_config=CONFIG), routing=routing, **options)


def _as_members(cls: type[FakeResearchProvider]) -> Iterator[None]:
    """``cls`` registered for research as ``first``, ``second`` and ``third``, for the test."""
    for name in MEMBERS:
        register_research_provider(name, type(f"{cls.__name__}_{name}", (cls,), {"name": name}))
    yield
    for name in MEMBERS:
        unregister_research_provider(name)


class _Slow(FakeResearchProvider):
    polls_before_done = 10**6


@pytest.fixture
def slow_research() -> Iterator[None]:
    """Each member a run that is still going after the wait."""
    yield from _as_members(_Slow)


# -- a job still going hands back a handle ---------------------------------------------


@pytest.mark.usefixtures("slow_research")
async def test_web_run_hands_back_a_handle_for_a_job_still_running() -> None:
    tools = _researching(research_wait=0.2)
    # Bounded, so a web_run that waits out the whole run fails here rather than hanging.
    pending = await asyncio.wait_for(ok_on(tools, MCP_TOOL_WEB_RUN, prompt="what changed in solar policy?"), 5)
    assert pending["tool"] == "research" and pending["decision"]["reason"] == "operator"
    assert pending["decision"]["router"] == "operator", "named as capabilities name it, not route_to_research"
    polled = await ok_on(tools, "research_status", handle=pending["handle"])
    assert polled["handle"] == pending["handle"], "the run is polled, never started again"


class _BothLostInPoll(FakeResearchProvider):
    """Runs that each take their own id, then whose polls run out of the deadline once two have started."""

    started: ClassVar[list[str]] = []
    both = asyncio.Event()

    def _start(self, request: ResearchRequest) -> ResearchProgress:
        self.started.append(request.query)
        if len(self.started) == 2:
            self.both.set()
        return ResearchProgress(job_id=f"run-{request.query}", state="running")

    async def _afetch(self, request: ResearchRequest, job_id: str) -> ResearchProgress:
        await self.both.wait()
        raise DeadlineExceededError(self.name, 0.1)


@pytest.fixture
def both_lost_in_poll() -> Iterator[None]:
    _BothLostInPoll.started, _BothLostInPoll.both = [], asyncio.Event()
    yield from _as_members(_BothLostInPoll)


@pytest.mark.usefixtures("both_lost_in_poll")
async def test_two_runs_whose_polls_run_out_at_once_each_keep_their_own_handle() -> None:
    tools = _researching(research_wait=5)
    runs = (ok_on(tools, MCP_TOOL_WEB_RUN, prompt=prompt) for prompt in ("alpha", "beta"))
    alpha, beta = await asyncio.wait_for(asyncio.gather(*runs), 5)
    assert alpha["job_id"].endswith("run-alpha") and beta["job_id"].endswith("run-beta")
    assert tools.store.get(alpha["handle"]).job is not None, "the paid run's handle is kept"


@pytest.mark.usefixtures("slow_research")
async def test_a_pending_note_says_how_long_the_tool_actually_waited() -> None:
    routing = McpRouting(ceiling=Budget(time_limit_s=0.3))
    tools = WebRouterTools(routing.build(provider_config=CONFIG), routing=routing, research_wait=25.0)
    pending = await asyncio.wait_for(ok_on(tools, "research", query="q", provider="first"), 5)
    assert _waited(pending) <= 0.3, "cut to the time the budget had left, not the tool's 25 s"


@pytest.mark.usefixtures("slow_research")
async def test_a_pending_note_from_web_run_counts_its_own_time_limit() -> None:
    tools = _researching(research_wait=25.0)
    pending = await asyncio.wait_for(ok_on(tools, MCP_TOOL_WEB_RUN, prompt="q", time_limit_s=0.3), 5)
    assert _waited(pending) <= 0.3, "cut to web_run's own time limit, not the tool's 25 s"


def _waited(pending: dict[str, Any]) -> float:
    return float(re.search(r"in the ([0-9.e-]+)s this tool waits", pending["note"]).group(1))  # type: ignore[union-attr]


# -- the effort a budget maps ---------------------------------------------------------


@pytest.fixture
def nimble_sent() -> Iterator[list[ResearchRequest]]:
    """A fake research backend registered as ``nimble``, so the real price list and effort table apply to it."""
    sent: list[ResearchRequest] = []

    class SentNimble(FakeResearchProvider):
        name = "nimble"

        def _start(self, request: ResearchRequest) -> ResearchProgress:
            sent.append(request)
            return super()._start(request)

    register_research_provider("nimble", SentNimble)
    yield sent
    unregister_research_provider("nimble")


async def test_the_research_tool_under_a_ceiling_runs_at_the_effort_the_budget_maps(
    nimble_sent: list[ResearchRequest],
) -> None:
    routing = McpRouting(ceiling=Budget(max_cost_usd=0.10))
    tools = WebRouterTools(routing.build(provider_config={"auto": {"chain": ["nimble"]}}), routing=routing)
    await ok_on(tools, "research", query="q")
    assert [request.effort for request in nimble_sent] == ["low"], "nimble's default has no price: it would refuse"


@pytest.mark.parametrize("asynchronous", [False, True])
async def test_a_submitted_runs_answer_records_the_effort_the_budget_mapped(
    nimble_sent: list[ResearchRequest], asynchronous: bool
) -> None:
    if asynchronous:
        async with AsyncWebRouter() as client, client.budget(Budget(max_cost_usd=0.10)):
            job = await client.submit_research("q", provider="nimble")
            answer, again = await job.aresult(), await job.aresult()
    else:
        with WebRouter() as client, client.budget(Budget(max_cost_usd=0.10)):
            job = client.submit_research("q", provider="nimble")
            answer, again = job.result(), job.result()
    assert [request.effort for request in nimble_sent] == ["low"] and again is answer, "copied once, then kept"
    assert answer.decision is not None and answer.decision.params == {"effort": "low"}, "as research() records it"


# -- a finished run's report reaches the model whole -------------------------------------

_REPORT = "alpha beta gamma delta " * 1100
"""About 25,000 characters: a typical research report, three times what an ordinary result may take."""


class _LongReport(FakeResearchProvider):
    def _progress(self, request: ResearchRequest) -> ResearchProgress:
        progress = super()._progress(request)
        if progress.response is None:
            return progress
        return progress.model_copy(update={"response": progress.response.model_copy(update={"answer": _REPORT})})


@pytest.fixture
def long_report() -> Iterator[None]:
    yield from _as_members(_LongReport)


@pytest.mark.usefixtures("long_report")
@pytest.mark.parametrize(
    ("tool", "arguments"), [(MCP_TOOL_WEB_RUN, {"prompt": "compare solar policy"}), ("research", {"query": "q"})]
)
async def test_a_finished_research_report_reaches_the_model_whole(tool: str, arguments: dict[str, Any]) -> None:
    shaped = await ok_on(_researching(), tool, **arguments)

    assert shaped["answer"] == _REPORT
    assert shaped["truncated"] is False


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
@pytest.mark.parametrize(("router", "tool"), [("route_to_research", "research"), ("route_to_browse", "browse")])
async def test_web_run_starts_a_job_whose_p90_fits_its_time_limit_but_not_the_wait(router: str, tool: str) -> None:
    routing = McpRouting.from_environ({ENV_MCP_ROUTER: f"{__name__}:{router}"})
    tools = WebRouterTools(routing.build(provider_config=CONFIG), routing=routing, research_wait=0.2, browse_wait=0.2)
    pending = await asyncio.wait_for(ok_on(tools, MCP_TOOL_WEB_RUN, prompt="q", time_limit_s=300), 5)
    assert pending["tool"] == tool and pending["state"] == "running", "the wait sets when to hand back, not what fits"
    assert tools.store.get(pending["handle"]).job is not None, "the started run is polled by its handle"


@pytest.mark.usefixtures("members", "slow_research", "three_minute_p90")
async def test_web_run_still_drops_a_job_whose_p90_is_over_its_time_limit() -> None:
    shaped = await ok_on(_researching(research_wait=0.2), MCP_TOOL_WEB_RUN, prompt="q", time_limit_s=100)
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
    yield from _as_members(_Reported)


@pytest.mark.usefixtures("reported_research")
async def test_web_run_charges_a_run_that_finishes_inside_the_wait_what_it_reported(priced: Table) -> None:
    priced.update(first=0.04)
    tools = _researching(research_wait=5)
    await ok_on(tools, MCP_TOOL_BUDGET_START, max_cost_usd=1.0, time_limit_s=300)
    shaped = await ok_on(tools, MCP_TOOL_WEB_RUN, prompt="q")
    status = (await ok_on(tools, MCP_TOOL_BUDGET_STATUS))["budget"]
    assert shaped["tool"] == "research" and (status["spent_usd"], status["reserved_usd"]) == (0.01, 0.0)


@pytest.mark.usefixtures("reported_research")
async def test_web_run_pending_handle_carries_the_charge_and_logs_one_answer(
    priced: Table, monkeypatch: pytest.MonkeyPatch
) -> None:
    priced.update(first=0.04)
    monkeypatch.setattr(_Reported, "polls_before_done", 2)
    tools = _researching(research_wait=0.0)
    sink = _Sink()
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

    (entry,) = sink.entries
    assert entry.method == "research" and entry.outcome == "answered"
    assert entry.decision_id == pending["decision"]["decision_id"]
    assert (entry.call_estimate_usd, entry.cost_usd, entry.cost_source) == (0.04, 0.01, COST_REPORTED)


class _FailsToStart(FakeResearchProvider):
    def _start(self, request: ResearchRequest) -> ResearchProgress:
        raise ProviderError(self.name, "upstream broke after taking the run")


@pytest.fixture
def fails_to_start() -> Iterator[None]:
    yield from _as_members(_FailsToStart)


@pytest.mark.usefixtures("fails_to_start")
async def test_web_run_logs_a_job_start_that_failed_after_it_may_have_billed() -> None:
    tools = _researching(research_wait=5)
    sink = _Sink()
    tools.router.log_spend(sink)
    failed, _ = await outcome(tools, MCP_TOOL_WEB_RUN, prompt="q")
    assert failed and sink.entries, "a start that raised after it may have billed is logged, as run() logs one"
    assert {(entry.method, entry.outcome) for entry in sink.entries} == {("research", OUTCOME_FAILED)}


class _Sink:
    def __init__(self) -> None:
        self.entries: list[SpendEntry] = []

    def record(self, entry: SpendEntry) -> None:
        self.entries.append(entry)
