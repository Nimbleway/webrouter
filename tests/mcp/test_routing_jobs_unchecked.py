"""``web_run``, ``research`` and ``browse`` on a job whose answer the router's own policy hooks could not decide on."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from tests.conftest import FakeBrowseProvider, FakeResearchProvider
from tests.mcp.conftest import ok_on
from tests.mcp.routing_job_helpers import as_research_members, researching
from tests.test_hooks_jobs_polls import Answers
from web_router import AsyncWebRouter, PolicyError, PolicyUnavailableError, ProviderError
from web_router.constants import MCP_TOOL_BROWSE, MCP_TOOL_RESEARCH, MCP_TOOL_RESEARCH_STATUS
from web_router.constants_mcp import MCP_TOOL_WEB_RUN
from web_router.exceptions import DeadlineExceededError
from web_router.mcp.server import call_tool
from web_router.mcp.tools import WebRouterTools
from web_router.registry import (
    register_browse_provider,
    register_research_provider,
    unregister_browse_provider,
    unregister_research_provider,
)
from web_router.types import ResearchProgress


@pytest.fixture
def research() -> Iterator[None]:
    yield from as_research_members(FakeResearchProvider)


@pytest.mark.usefixtures("research")
@pytest.mark.parametrize(
    "again", [None, ProviderError("tavily", "SECRET"), PolicyUnavailableError("still down"), ValueError("SECRET bug")]
)
async def test_a_finished_run_with_an_unchecked_answer_says_so_and_its_poll_checks_again(
    again: Exception | None, caplog: pytest.LogCaptureFixture
) -> None:
    tools = researching(research_wait=5)
    tools.router._hooks = [Answers(PolicyUnavailableError("down"), *([again] if again else []), "filtered")]
    ran = await ok_on(tools, MCP_TOOL_WEB_RUN, prompt="q")
    assert ran["state"] == "completed" and "answer" not in ran
    assert "still going" not in ran["note"] and f"research_status with handle {ran['handle']!r}" in ran["note"]
    if again:
        polled = await ok_on(tools, MCP_TOOL_RESEARCH_STATUS, handle=ran["handle"])
        assert (polled["state"], polled["note"]) == ("completed", ran["note"]) and "SECRET" not in caplog.text
    assert (await ok_on(tools, MCP_TOOL_RESEARCH_STATUS, handle=ran["handle"]))["answer"] == "filtered"


class _Started:
    starts = 0

    def _counted(self) -> None:
        type(self).starts += 1


class _Research(_Started, FakeResearchProvider):
    async def _astart(self, request: Any) -> Any:
        self._counted()
        return await super()._astart(request)


class _Browse(_Started, FakeBrowseProvider):
    async def _astart(self, request: Any) -> Any:
        self._counted()
        return await super()._astart(request)


@pytest.fixture
def backends() -> Iterator[dict[str, type[_Started]]]:
    _Research.starts = _Browse.starts = 0
    register_research_provider("fake", _Research)
    register_browse_provider("fake", _Browse)
    yield {MCP_TOOL_RESEARCH: _Research, MCP_TOOL_BROWSE: _Browse}
    unregister_research_provider("fake")
    unregister_browse_provider("fake")


_ASKS = [(MCP_TOOL_RESEARCH, {"query": "q"}), (MCP_TOOL_BROWSE, {"task": "t"})]


@pytest.mark.parametrize(("tool", "ask"), _ASKS)
@pytest.mark.parametrize(
    "end",
    [PolicyUnavailableError("down"), DeadlineExceededError("search", 1.0), ValueError("SECRET bug")],
)
async def test_a_job_tool_hands_back_the_handle_of_a_run_its_hooks_could_not_decide_on(
    tool: str,
    ask: dict[str, str],
    end: Exception,
    backends: dict[str, type[_Started]],
    caplog: pytest.LogCaptureFixture,
) -> None:
    hook = Answers(end, "filtered")
    tools = WebRouterTools(AsyncWebRouter("fake", hooks=[hook]))
    ran = await ok_on(tools, tool, provider="fake", **ask)
    assert ran["state"] == "completed" and "answer" not in ran
    assert "still going" not in ran["note"] and f"{tool}_status with handle {ran['handle']!r}" in ran["note"]
    assert "SECRET" not in caplog.text + str(ran) and "no decision from its policy check yet" in caplog.text
    assert (await ok_on(tools, f"{tool}_status", handle=ran["handle"]))["answer"] == "filtered"
    assert (backends[tool].starts, hook.checks) == (1, 2)


@pytest.mark.parametrize(("tool", "ask"), _ASKS)
async def test_a_refused_answer_is_an_error_and_no_handle(
    tool: str, ask: dict[str, str], backends: dict[str, type[_Started]]
) -> None:
    tools = WebRouterTools(AsyncWebRouter("fake", hooks=[Answers(PolicyError("not allowed"))]))
    refused = await call_tool(tools, tool, {"provider": "fake", **ask})
    assert refused.is_error and "not allowed" in str(refused.content) and "handle" not in str(refused.content)


@pytest.mark.parametrize(("tool", "ask"), _ASKS)
async def test_a_failed_run_is_still_an_error(
    tool: str, ask: dict[str, str], backends: dict[str, type[_Started]], monkeypatch: pytest.MonkeyPatch
) -> None:
    how, status = {MCP_TOOL_RESEARCH: ("fails_with", "it failed"), MCP_TOOL_BROWSE: ("reported", "FAILED")}[tool]
    monkeypatch.setattr(backends[tool], how, status)
    failed = await call_tool(WebRouterTools(AsyncWebRouter("fake")), tool, {"provider": "fake", **ask})
    assert failed.is_error and "failed" in str(failed.content)


@pytest.mark.parametrize("hooks", [[], [Answers("filtered")]], ids=["no-hooks", "hooks"])
async def test_a_run_that_completed_with_no_answer_is_no_unchecked_one(
    hooks: list[Any], backends: dict[str, type[_Started]], monkeypatch: pytest.MonkeyPatch
) -> None:
    empty = ResearchProgress(job_id="job-1", state="completed", detail="empty output")
    monkeypatch.setattr(backends[MCP_TOOL_RESEARCH], "_progress", lambda self, request: empty)
    tools = WebRouterTools(AsyncWebRouter("fake", hooks=hooks))
    failed = await call_tool(tools, MCP_TOOL_RESEARCH, {"provider": "fake", "query": "q"})
    assert failed.is_error and "empty output" in str(failed.content)
    handle = tools.store.add(MCP_TOOL_RESEARCH, job=await tools.router.submit_research("q")).handle
    assert "note" not in await ok_on(tools, MCP_TOOL_RESEARCH_STATUS, handle=handle)
