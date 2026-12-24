"""A measured job whose start raises after it may have billed."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from tests.conftest import FakeResearchProvider
from tests.mcp.conftest import outcome
from tests.mcp.routing_job_helpers import as_research_members, researching
from tests.spend_helpers import Kept
from web_router.constants_mcp import MCP_TOOL_WEB_RUN
from web_router.constants_spend import OUTCOME_FAILED
from web_router.exceptions import ProviderError
from web_router.types import ResearchProgress, ResearchRequest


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
