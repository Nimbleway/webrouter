"""web_run on a job, and a job's start under a budget: the handle it hands back, the wait it reports, the effort.

As in :mod:`tests.mcp.test_routing_tools`, over the fake members with the test's own prices.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Iterator
from time import monotonic
from types import SimpleNamespace
from typing import Any, ClassVar

import pytest

from tests.conftest import FakeResearchProvider
from tests.mcp.conftest import CONFIG, ok_on
from tests.mcp.routing_job_helpers import as_research_members, researching
from tests.mcp.routing_job_helpers import slow_research as slow_research
from web_router import AsyncWebRouter, WebRouter
from web_router.constants_mcp import MCP_TOOL_WEB_RUN
from web_router.exceptions import DeadlineExceededError
from web_router.mcp.routing_config import McpRouting
from web_router.mcp.tools import WebRouterTools
from web_router.registry import (
    register_research_provider,
    unregister_research_provider,
)
from web_router.routing import Budget
from web_router.types import ResearchProgress, ResearchRequest

# -- a job still going hands back a handle ---------------------------------------------


@pytest.mark.usefixtures("slow_research")
async def test_web_run_hands_back_a_handle_for_a_job_still_running() -> None:
    tools = researching(research_wait=0.2)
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
    yield from as_research_members(_BothLostInPoll)


@pytest.mark.usefixtures("both_lost_in_poll")
async def test_two_runs_whose_polls_run_out_at_once_each_keep_their_own_handle() -> None:
    tools = researching(research_wait=5)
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
async def test_a_pending_note_from_web_run_counts_the_time_left_after_submission(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = monotonic()
    clock = SimpleNamespace(monotonic=lambda: now)
    monkeypatch.setattr("web_router.providers._deadline.time", clock)
    monkeypatch.setattr("web_router.providers.base.time", clock)

    async def start(provider: FakeResearchProvider, request: ResearchRequest) -> ResearchProgress:
        nonlocal now
        now += 2.0
        return provider._start(request)

    async def poll(provider: FakeResearchProvider, request: ResearchRequest, job_id: str) -> ResearchProgress:
        nonlocal now
        now += 1.0
        return provider._fetch(request, job_id)

    monkeypatch.setattr(FakeResearchProvider, "_astart", start)
    monkeypatch.setattr(FakeResearchProvider, "_afetch", poll)
    tools = researching(research_wait=25.0)

    pending = await asyncio.wait_for(ok_on(tools, MCP_TOOL_WEB_RUN, prompt="q", time_limit_s=3.0), 5)

    assert pending["state"] == "running"
    assert _waited(pending) == 1.0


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
    assert [request.effort for request in nimble_sent] == ["low"], "the budget maps low, the cheapest effort that fits"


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
    yield from as_research_members(_LongReport)


@pytest.mark.usefixtures("long_report")
@pytest.mark.parametrize(
    ("tool", "arguments"), [(MCP_TOOL_WEB_RUN, {"prompt": "compare solar policy"}), ("research", {"query": "q"})]
)
async def test_a_finished_research_report_reaches_the_model_whole(tool: str, arguments: dict[str, Any]) -> None:
    shaped = await ok_on(researching(), tool, **arguments)

    assert shaped["answer"] == _REPORT
    assert shaped["truncated"] is False
