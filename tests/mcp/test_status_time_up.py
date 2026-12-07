"""Status notes when a call deadline, a task budget, or the connection ceiling runs out."""

from __future__ import annotations

import asyncio
import re
import time
from types import SimpleNamespace
from typing import Any

import pytest

from tests.conftest import FakeBrowseProvider, FakeResearchProvider
from tests.mcp.conftest import FAKE
from tests.mcp.status_helpers import quick_polls as quick_polls
from tests.mcp.status_helpers import start_research, status_payload
from web_router.constants import (
    MCP_TOOL_BROWSE,
    MCP_TOOL_BROWSE_STATUS,
    MCP_TOOL_BUDGET_START,
    MCP_TOOL_RESEARCH_STATUS,
)
from web_router.mcp.budget import ConnectionBudget
from web_router.mcp.server import call_tool
from web_router.mcp.tools import WebRouterTools
from web_router.providers._deadline import call_deadline
from web_router.providers.base import ResearchJob
from web_router.registry import (
    register_browse_provider,
    register_research_provider,
    unregister_browse_provider,
    unregister_research_provider,
)
from web_router.routing.contract import Budget
from web_router.types import ResearchProgress


async def _past_its_time_limit(tools: WebRouterTools) -> None:
    """A task budget whose time limit has run out."""
    assert not (await call_tool(tools, MCP_TOOL_BUDGET_START, {"max_cost_usd": 1.0, "time_limit_s": 0.05})).is_error
    await asyncio.sleep(0.1)


async def _quick_poll(tools: WebRouterTools, tool: str, handle: str) -> dict[str, Any]:
    started = time.monotonic()
    payload = status_payload(await call_tool(tools, tool, {"handle": handle}))
    assert time.monotonic() - started < 1.0  # nothing left to wait
    return payload


async def test_a_poll_with_an_expired_call_deadline_says_the_time_is_up(
    tools: WebRouterTools, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(FakeResearchProvider, "polls_before_done", 1_000)
    handle = await start_research(tools, 5.0)
    status_payload(await call_tool(tools, MCP_TOOL_BUDGET_START, {"max_cost_usd": 1.0, "time_limit_s": 60.0}))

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
        handle = await start_research(tools, 5.0)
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
        handle = await start_research(tools, 5.0)
        assert not (await call_tool(tools, MCP_TOOL_BUDGET_START, {"max_cost_usd": 1.0, "time_limit_s": 0.3})).is_error

        started = time.monotonic()
        payload = status_payload(await call_tool(tools, MCP_TOOL_RESEARCH_STATUS, {"handle": handle}))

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
        handle = await start_research(tools, 0.2)
        await _past_its_time_limit(tools)
        assert not (await call_tool(tools, MCP_TOOL_BUDGET_START, {"max_cost_usd": 1.0, "time_limit_s": 60})).is_error

        started = time.monotonic()
        payload = status_payload(await call_tool(tools, MCP_TOOL_RESEARCH_STATUS, {"handle": handle}))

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
    handle = await start_research(tools, 5.0)
    now = 0.0
    monkeypatch.setattr("web_router.routing.pool.time", SimpleNamespace(monotonic=lambda: now))
    tools.budget = ConnectionBudget(Budget(time_limit_s=ceiling))
    status_payload(await call_tool(tools, MCP_TOOL_BUDGET_START, {"max_cost_usd": 1.0, "time_limit_s": 1.0}))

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
        status_payload(await call_tool(tools, MCP_TOOL_BUDGET_START, {"max_cost_usd": 1.0, "time_limit_s": 60}))
        now = 2.0
        release.set()

    payload = status_payload(poll.result())
    assert payload["state"] == "running"
    assert expected_note in payload["note"]


async def test_a_browse_poll_past_the_time_limit_says_the_time_is_up(tools: WebRouterTools) -> None:
    class SlowBrowseProvider(FakeBrowseProvider):
        polls_before_done = 1_000

    register_browse_provider(FAKE, SlowBrowseProvider)
    try:
        pending = status_payload(await call_tool(tools, MCP_TOOL_BROWSE, {"task": "find it"}))
        assert pending["state"] == "running"
        tools.browse_wait = 5.0
        await _past_its_time_limit(tools)

        payload = await _quick_poll(tools, MCP_TOOL_BROWSE_STATUS, str(pending["handle"]))

        assert "time limit has run out" in payload["note"] and "no need to pause" not in payload["note"]
    finally:
        unregister_browse_provider(FAKE)
