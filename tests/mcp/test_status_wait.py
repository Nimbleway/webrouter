"""``research_status`` and ``browse_status`` wait on their job, as ``research`` and ``browse`` do.

Answering at once left the pacing to the model, which polled in a tight loop or spent its turns on polls. Each
status call now waits up to the starting tool's wait, answers the moment the job stops, and otherwise says it is
still going. Jobs here are polled every hundredth of a second, so the waits run in a test's time.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from types import SimpleNamespace
from typing import Any

import pytest

from tests.conftest import FakeBrowseProvider, FakeResearchProvider
from tests.mcp.conftest import FAKE
from web_router import AsyncWebRouter
from web_router.constants import (
    MCP_REDACTED,
    MCP_TOOL_BROWSE,
    MCP_TOOL_BROWSE_STATUS,
    MCP_TOOL_BUDGET_START,
    MCP_TOOL_RESEARCH,
    MCP_TOOL_RESEARCH_STATUS,
)
from web_router.exceptions import ProviderError
from web_router.mcp.budget import ConnectionBudget
from web_router.mcp.server import call_tool, list_tools
from web_router.mcp.tools import WebRouterTools
from web_router.providers._deadline import call_deadline
from web_router.providers.base import Job, ResearchJob
from web_router.registry import (
    register_browse_provider,
    register_research_provider,
    unregister_browse_provider,
    unregister_research_provider,
)
from web_router.routing.contract import Budget
from web_router.types import ResearchProgress


@pytest.fixture(autouse=True)
def quick_polls(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Job, "poll_interval", 0.01)
    monkeypatch.setattr(Job, "poll_max_interval", 0.01)


def _payload(result: Any) -> dict[str, Any]:
    assert not result.is_error, result.content[0].text
    return dict(json.loads(result.content[0].text))


async def _started(tools: WebRouterTools, wait: float) -> str:
    """A research run left going by ``research`` (the fixture's zero wait), then the status tool's wait set."""
    pending = _payload(await call_tool(tools, MCP_TOOL_RESEARCH, {"query": "why"}))
    assert pending["state"] == "running"
    tools.research_wait = wait
    return str(pending["handle"])


async def test_a_run_that_finishes_inside_the_wait_is_answered_by_one_status_call(tools: WebRouterTools) -> None:
    class SlowResearchProvider(FakeResearchProvider):
        polls_before_done = 5

    register_research_provider(FAKE, SlowResearchProvider)
    try:
        handle = await _started(tools, 5.0)

        answered = _payload(await call_tool(tools, MCP_TOOL_RESEARCH_STATUS, {"handle": handle}))

        assert answered["state"] == "completed"
        assert answered["answer"] == "the answer"
        assert tools.router.get_research_provider(FAKE).polls == 5  # type: ignore[attr-defined]
    finally:
        unregister_research_provider(FAKE)


async def test_a_run_still_going_after_the_wait_says_to_call_again(tools: WebRouterTools) -> None:
    class SlowResearchProvider(FakeResearchProvider):
        polls_before_done = 1_000

    register_research_provider(FAKE, SlowResearchProvider)
    try:
        handle = await _started(tools, 0.05)

        payload = _payload(await call_tool(tools, MCP_TOOL_RESEARCH_STATUS, {"handle": handle}))

        assert payload["state"] == "running"
        assert "answer" not in payload
        assert MCP_TOOL_RESEARCH_STATUS in payload["note"] and repr(handle) in payload["note"]
        assert tools.router.get_research_provider(FAKE).polls > 1  # type: ignore[attr-defined]
    finally:
        unregister_research_provider(FAKE)


async def test_a_run_that_fails_during_the_wait_is_reported_as_its_state(tools: WebRouterTools) -> None:
    class FailingResearchProvider(FakeResearchProvider):
        polls_before_done = 1_000

        def _fetch(self, request: Any, job_id: str) -> Any:
            if self.polls >= 2:
                self.fails_with = "the backend gave up"
            return super()._fetch(request, job_id)

    register_research_provider(FAKE, FailingResearchProvider)
    try:
        handle = await _started(tools, 5.0)

        payload = _payload(await call_tool(tools, MCP_TOOL_RESEARCH_STATUS, {"handle": handle}))

        assert payload["state"] == "failed"
        assert payload["detail"] == "the backend gave up"
        assert "note" not in payload
    finally:
        unregister_research_provider(FAKE)


async def test_a_poll_that_fails_while_the_run_is_going_is_a_tool_error(tools: WebRouterTools) -> None:
    class RefusingResearchProvider(FakeResearchProvider):
        polls_before_done = 1_000
        refusing = False

        def _fetch(self, request: Any, job_id: str) -> Any:
            if self.refusing:
                raise ProviderError(self.name, "the key was revoked")
            return super()._fetch(request, job_id)

    register_research_provider(FAKE, RefusingResearchProvider)
    try:
        handle = await _started(tools, 5.0)
        RefusingResearchProvider.refusing = True

        result = await call_tool(tools, MCP_TOOL_RESEARCH_STATUS, {"handle": handle})

        assert result.is_error
        assert "the key was revoked" in result.content[0].text
    finally:
        unregister_research_provider(FAKE)


async def test_browse_status_waits_for_a_task_that_finishes_inside_the_wait(tools: WebRouterTools) -> None:
    class SlowBrowseProvider(FakeBrowseProvider):
        polls_before_done = 5

    register_browse_provider(FAKE, SlowBrowseProvider)
    try:
        pending = _payload(await call_tool(tools, MCP_TOOL_BROWSE, {"task": "find the price"}))
        tools.browse_wait = 5.0

        answered = _payload(await call_tool(tools, MCP_TOOL_BROWSE_STATUS, {"handle": pending["handle"]}))

        assert answered["state"] == "completed"
        assert answered["answer"] == "the answer"
    finally:
        unregister_browse_provider(FAKE)


async def test_a_task_still_going_keeps_its_note_when_its_detail_is_redacted(tools: WebRouterTools) -> None:
    class LeakyRunningBrowseProvider(FakeBrowseProvider):
        polls_before_done = 1_000

        def _progress(self, request: Any) -> Any:
            progress = super()._progress(request)
            return progress.model_copy(update={"detail": "live at wss://connect.example.test/?token=SEKRIT"})

    register_browse_provider(FAKE, LeakyRunningBrowseProvider)
    try:
        pending = _payload(await call_tool(tools, MCP_TOOL_BROWSE, {"task": "find the price"}))
        tools.browse_wait = 0.05

        payload = _payload(await call_tool(tools, MCP_TOOL_BROWSE_STATUS, {"handle": pending["handle"]}))

        assert payload["state"] == "running"
        assert "SEKRIT" not in json.dumps(payload)
        # Both said: call again, and what was taken out.
        assert MCP_TOOL_BROWSE_STATUS in payload["note"] and repr(pending["handle"]) in payload["note"]
        assert MCP_REDACTED in payload["note"]
    finally:
        unregister_browse_provider(FAKE)


def test_each_status_tool_says_how_long_it_waits(all_runnable: None) -> None:
    tools = WebRouterTools(AsyncWebRouter(), research_wait=12.0, browse_wait=7.0)
    described = {tool.name: tool.description for tool in list_tools(tools).tools}

    assert "12s" in described[MCP_TOOL_RESEARCH_STATUS]
    assert "7s" in described[MCP_TOOL_BROWSE_STATUS]


async def _past_its_time_limit(tools: WebRouterTools) -> None:
    """A task budget whose time limit has run out."""
    assert not (await call_tool(tools, MCP_TOOL_BUDGET_START, {"max_cost_usd": 1.0, "time_limit_s": 0.05})).is_error
    await asyncio.sleep(0.1)


async def _quick_poll(tools: WebRouterTools, tool: str, handle: str) -> dict[str, Any]:
    started = time.monotonic()
    payload = _payload(await call_tool(tools, tool, {"handle": handle}))
    assert time.monotonic() - started < 1.0  # nothing left to wait
    return payload


async def test_a_poll_with_an_expired_call_deadline_says_the_time_is_up(
    tools: WebRouterTools, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(FakeResearchProvider, "polls_before_done", 1_000)
    handle = await _started(tools, 5.0)
    _payload(await call_tool(tools, MCP_TOOL_BUDGET_START, {"max_cost_usd": 1.0, "time_limit_s": 60.0}))

    with call_deadline(0.0):
        payload = await _quick_poll(tools, MCP_TOOL_RESEARCH_STATUS, handle)

    assert payload["state"] == "running"
    assert "time limit has run out" in payload["note"]


async def test_a_poll_past_the_time_limit_says_to_answer_rather_than_call_again(tools: WebRouterTools) -> None:
    """Past the limit the wait is cut to nothing: a note saying "call again, no need to pause" was a tight loop."""

    class SlowResearchProvider(FakeResearchProvider):
        polls_before_done = 1_000

    register_research_provider(FAKE, SlowResearchProvider)
    try:
        handle = await _started(tools, 5.0)
        await _past_its_time_limit(tools)

        payload = await _quick_poll(tools, MCP_TOOL_RESEARCH_STATUS, handle)

        assert payload["state"] == "running"
        assert "waited 0s" in payload["note"] and "time limit has run out" in payload["note"]
        # Neither "call again" nor a way to more time: the limit is the caller's, and a new task can't outlast an
        # expired connection ceiling or be started where the allowlist leaves budget_start off.
        assert "no need to pause" not in payload["note"] and MCP_TOOL_BUDGET_START not in payload["note"]
    finally:
        unregister_research_provider(FAKE)


async def test_a_poll_that_waits_out_the_last_of_the_time_says_how_long_it_waited(tools: WebRouterTools) -> None:
    class SlowResearchProvider(FakeResearchProvider):
        polls_before_done = 1_000

    register_research_provider(FAKE, SlowResearchProvider)
    try:
        handle = await _started(tools, 5.0)
        assert not (await call_tool(tools, MCP_TOOL_BUDGET_START, {"max_cost_usd": 1.0, "time_limit_s": 0.3})).is_error

        started = time.monotonic()
        payload = _payload(await call_tool(tools, MCP_TOOL_RESEARCH_STATUS, {"handle": handle}))

        assert 0.2 <= time.monotonic() - started < 1.0
        waited = re.search(r"waited ([\d.]+)s", payload["note"])
        assert waited and float(waited.group(1)) >= 0.2  # the wait it made, not the nothing left after it
        assert "time limit has run out" in payload["note"]
    finally:
        unregister_research_provider(FAKE)


async def test_a_new_budget_lets_the_poll_wait_again(tools: WebRouterTools) -> None:
    """The time-up note is per call: with time left again, a poll waits and says to call again."""

    class SlowResearchProvider(FakeResearchProvider):
        polls_before_done = 1_000

    register_research_provider(FAKE, SlowResearchProvider)
    try:
        handle = await _started(tools, 0.2)
        await _past_its_time_limit(tools)
        assert not (await call_tool(tools, MCP_TOOL_BUDGET_START, {"max_cost_usd": 1.0, "time_limit_s": 60})).is_error

        started = time.monotonic()
        payload = _payload(await call_tool(tools, MCP_TOOL_RESEARCH_STATUS, {"handle": handle}))

        assert time.monotonic() - started >= 0.2
        assert "no need to pause" in payload["note"]
    finally:
        unregister_research_provider(FAKE)


@pytest.mark.parametrize(
    ("ceiling", "expected_note"),
    [
        pytest.param(None, "no need to pause", id="replacement-has-time"),
        pytest.param(1.5, "time limit has run out", id="connection-has-expired"),
    ],
)
async def test_an_in_flight_poll_gives_guidance_for_the_replacement_budget(
    tools: WebRouterTools, monkeypatch: pytest.MonkeyPatch, ceiling: float | None, expected_note: str
) -> None:
    monkeypatch.setattr(FakeResearchProvider, "polls_before_done", 1_000)
    handle = await _started(tools, 5.0)
    now = 0.0
    monkeypatch.setattr("web_router.routing.pool.time", SimpleNamespace(monotonic=lambda: now))
    tools.budget = ConnectionBudget(Budget(time_limit_s=ceiling))
    _payload(await call_tool(tools, MCP_TOOL_BUDGET_START, {"max_cost_usd": 1.0, "time_limit_s": 1.0}))

    waiting, release = asyncio.Event(), asyncio.Event()

    async def wait_for_reset(job: ResearchJob, wait: float) -> ResearchProgress:
        assert wait == 1.0  # The in-flight poll keeps its original wait limit.
        waiting.set()
        await release.wait()
        return job.progress

    monkeypatch.setattr("web_router.mcp.tools.settle", wait_for_reset)
    async with asyncio.timeout(5), asyncio.TaskGroup() as group:
        poll = group.create_task(call_tool(tools, MCP_TOOL_RESEARCH_STATUS, {"handle": handle}))
        await waiting.wait()
        _payload(await call_tool(tools, MCP_TOOL_BUDGET_START, {"max_cost_usd": 1.0, "time_limit_s": 60}))
        now = 2.0
        release.set()

    payload = _payload(poll.result())
    assert payload["state"] == "running"
    assert expected_note in payload["note"]


async def test_a_browse_poll_past_the_time_limit_says_the_time_is_up(tools: WebRouterTools) -> None:
    class SlowBrowseProvider(FakeBrowseProvider):
        polls_before_done = 1_000

    register_browse_provider(FAKE, SlowBrowseProvider)
    try:
        pending = _payload(await call_tool(tools, MCP_TOOL_BROWSE, {"task": "find it"}))
        assert pending["state"] == "running"
        tools.browse_wait = 5.0
        await _past_its_time_limit(tools)

        payload = await _quick_poll(tools, MCP_TOOL_BROWSE_STATUS, str(pending["handle"]))

        assert "time limit has run out" in payload["note"] and "no need to pause" not in payload["note"]
    finally:
        unregister_browse_provider(FAKE)
