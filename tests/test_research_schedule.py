"""How soon a finished job is noticed, and how many status calls that takes. Nothing here sleeps."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from tests.conftest import FakeBrowseProvider, FakeResearchProvider
from web_router.constants import RESEARCH_POLL_MAX_INTERVAL
from web_router.providers import base
from web_router.types import BrowseRequest, ResearchRequest


@pytest.fixture
def slept(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The gaps between the status calls, in seconds; the clock inside ``providers.base`` moves by them alone."""
    gaps: list[float] = []

    async def asleep(seconds: float) -> None:
        gaps.append(seconds)

    monkeypatch.setattr(base, "time", SimpleNamespace(monotonic=lambda: sum(gaps), sleep=gaps.append))
    monkeypatch.setattr(base, "asyncio", SimpleNamespace(sleep=asleep))
    return gaps


@pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
async def test_a_finished_run_is_noticed_soon_without_many_status_calls(slept: list[float], asynchronous: bool) -> None:
    """A run that finishes between two status calls waits for the next one, so a gap is at most two seconds and a
    tenth of the time already waited. A backend may count status calls against its rate limit, so they stay few."""
    provider = type("Slow", (FakeResearchProvider,), {"polls_before_done": 60})()
    request = ResearchRequest(query="how did the 2022 world cup final end")

    await provider.aresearch(request, timeout=None) if asynchronous else provider.research(request, timeout=None)

    waited, in_first_minute = 0.0, 0
    for gap in slept:
        assert gap <= 2 + waited / 10 + 1e-9, f"a gap of {gap:.1f} s after {waited:.1f} s"
        waited += gap
        in_first_minute += waited <= 60
    assert in_first_minute <= 15
    assert max(slept) == RESEARCH_POLL_MAX_INTERVAL


def test_a_browse_task_keeps_the_gaps_of_any_job(slept: list[float]) -> None:
    provider = type("Slow", (FakeBrowseProvider,), {"polls_before_done": 8})()

    provider.browse(BrowseRequest(task="find the opening hours"), timeout=None)

    assert slept[:4] == [2.0, 3.0, 4.5, 6.75]
    assert slept[-1] == 15.0
