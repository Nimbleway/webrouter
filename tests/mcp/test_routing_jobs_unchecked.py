"""``web_run`` on a job whose answer the router's own policy hooks could not decide on."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from tests.conftest import FakeResearchProvider
from tests.mcp.conftest import ok_on
from tests.mcp.routing_job_helpers import as_research_members, researching
from tests.test_hooks_jobs_polls import Answers
from web_router import PolicyUnavailableError, ProviderError
from web_router.constants import MCP_TOOL_RESEARCH_STATUS
from web_router.constants_mcp import MCP_TOOL_WEB_RUN


@pytest.fixture
def research() -> Iterator[None]:
    yield from as_research_members(FakeResearchProvider)


@pytest.mark.usefixtures("research")
@pytest.mark.parametrize("again", [None, ProviderError("tavily", "the hook's own search failed")])
async def test_a_finished_run_with_an_unchecked_answer_says_so_and_its_poll_checks_again(
    again: Exception | None,
) -> None:
    tools = researching(research_wait=5)
    tools.router._hooks = [Answers(PolicyUnavailableError("down"), *([again] if again else []), "filtered")]
    ran = await ok_on(tools, MCP_TOOL_WEB_RUN, prompt="q")
    assert ran["state"] == "completed" and "answer" not in ran
    assert "still going" not in ran["note"] and f"research_status with handle {ran['handle']!r}" in ran["note"]
    if again:
        polled = await ok_on(tools, MCP_TOOL_RESEARCH_STATUS, handle=ran["handle"])
        assert (polled["state"], polled["note"]) == ("completed", ran["note"])
    assert (await ok_on(tools, MCP_TOOL_RESEARCH_STATUS, handle=ran["handle"]))["answer"] == "filtered"
