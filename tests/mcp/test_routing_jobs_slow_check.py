"""``web_run``, ``research`` and ``browse`` on a finished run whose policy hooks are still checking its answer."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from typing import Any

import pytest

from tests.conftest import FakeBrowseProvider, FakeResearchProvider
from tests.mcp.conftest import ok_on
from tests.mcp.routing_job_helpers import as_research_members, researching
from tests.spend_helpers import Kept
from tests.test_hooks_jobs_polls import Answers
from web_router import AsyncWebRouter, client_plan_jobs
from web_router.constants import MCP_RESEARCH_WAIT, MCP_TOOL_BROWSE, MCP_TOOL_RESEARCH
from web_router.constants_mcp import MCP_TOOL_WEB_RUN
from web_router.mcp import jobs
from web_router.mcp.tools import WebRouterTools
from web_router.providers.base import ResearchJob
from web_router.registry import (
    register_browse_provider,
    register_research_provider,
    unregister_browse_provider,
    unregister_research_provider,
)

_ASKS: dict[str, dict[str, str]] = {
    MCP_TOOL_RESEARCH: {"provider": "fake", "query": "q"},
    MCP_TOOL_BROWSE: {"provider": "fake", "task": "t"},
    MCP_TOOL_WEB_RUN: {"prompt": "q"},
}


@pytest.fixture(autouse=True)
def backends() -> Iterator[None]:
    register_research_provider("fake", FakeResearchProvider)
    register_browse_provider("fake", FakeBrowseProvider)
    yield from as_research_members(FakeResearchProvider)
    unregister_research_provider("fake")
    unregister_browse_provider("fake")


def _tools(tool: str, hook: Answers) -> tuple[WebRouterTools, Kept]:
    """A session with ``hook`` on its router, and the runs it is charged for."""
    tools = researching() if tool == MCP_TOOL_WEB_RUN else WebRouterTools(AsyncWebRouter("fake"))
    kept = Kept()
    tools.router._hooks = [hook]
    tools.router.log_spend(kept)
    return tools, kept


def _limit(monkeypatch: pytest.MonkeyPatch, seconds: float) -> None:
    for module in (jobs, client_plan_jobs):
        assert module.JOB_CHECK_WAIT == MCP_RESEARCH_WAIT
        monkeypatch.setattr(module, "JOB_CHECK_WAIT", seconds)


@pytest.mark.parametrize("tool", _ASKS)
async def test_a_check_that_does_not_end_leaves_the_handle_and_the_next_poll_waits_for_it(
    tool: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _limit(monkeypatch, 0.05)
    hook = Answers("filtered")
    hook.go.clear()
    tools, kept = _tools(tool, hook)
    tools.research_wait = tools.browse_wait = 0.05
    async with asyncio.timeout(3):  # the hook holds its check for 5 s
        ran = await ok_on(tools, tool, **_ASKS[tool])
        status = f"{ran.get('tool', tool)}_status"
        polled = await ok_on(tools, status, handle=ran["handle"])
    for shown in (ran, polled):
        assert shown["state"] == "completed" and "answer" not in shown
        assert f"{status} with handle {ran['handle']!r}" in shown["note"]
    for module in (jobs, client_plan_jobs):
        monkeypatch.setattr(module, "JOB_CHECK_WAIT", 5)
    hook.go.set()
    assert (await ok_on(tools, status, handle=ran["handle"]))["answer"] == "filtered"
    assert (hook.checks, len(kept.entries)) == (1, 1)


@pytest.mark.parametrize("tool", _ASKS)
async def test_a_check_that_outlasts_the_tool_s_wait_for_the_run_still_brings_the_answer(tool: str) -> None:
    hook = Answers("filtered")
    hook.go.clear()
    tools, _ = _tools(tool, hook)
    tools.research_wait = tools.browse_wait = 0.0
    asyncio.get_running_loop().call_later(0.2, hook.go.set)
    assert (await ok_on(tools, tool, **_ASKS[tool]))["answer"] == "filtered"


async def test_a_run_that_ends_late_in_the_wait_leaves_its_check_the_full_time(monkeypatch: pytest.MonkeyPatch) -> None:
    _limit(monkeypatch, 1.0)
    monkeypatch.setattr(FakeResearchProvider, "polls_before_done", 2)
    monkeypatch.setattr(ResearchJob, "poll_interval", 0.7)
    hook = Answers("filtered")
    hook.go.clear()
    tools, _ = _tools(MCP_TOOL_RESEARCH, hook)
    tools.research_wait = 1.0
    asyncio.get_running_loop().call_later(1.3, hook.go.set)  # past the check's time alone, inside both
    assert (await ok_on(tools, MCP_TOOL_RESEARCH, provider="fake", query="q"))["answer"] == "filtered"


async def test_a_status_request_that_outlasts_both_waits_leaves_the_handle_too(monkeypatch: pytest.MonkeyPatch) -> None:
    async def stalled(*_: Any, **__: Any) -> Any:
        await asyncio.sleep(5)

    _limit(monkeypatch, 0.05)
    monkeypatch.setattr(FakeResearchProvider, "polls_before_done", 1)
    monkeypatch.setattr(FakeResearchProvider, "_afetch", stalled)
    tools, _ = _tools(MCP_TOOL_RESEARCH, Answers("filtered"))
    tools.research_wait = 0.05
    ran = await ok_on(tools, MCP_TOOL_RESEARCH, provider="fake", query="q")
    assert ran["handle"] and ran["state"] != "completed" and "still going" in ran["note"]


async def test_a_run_with_no_hooks_is_waited_for_as_before(monkeypatch: pytest.MonkeyPatch) -> None:
    _limit(monkeypatch, -100.0)  # past at once, were it applied
    tools = WebRouterTools(AsyncWebRouter("fake"))
    ran: dict[str, Any] = await ok_on(tools, MCP_TOOL_RESEARCH, provider="fake", query="q")
    assert ran["answer"]
