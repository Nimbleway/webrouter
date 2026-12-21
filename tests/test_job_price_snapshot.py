"""A planned job's answer, read after the prices change, is metered at the snapshot it started under. Offline:
Browser Use is keyed with a fake key and its start and poll replaced."""

from __future__ import annotations

from typing import Any

import pytest

from tests.test_router_measured_costs import MEASURED, PROMPT, TASK, Measuring
from web_router import AsyncWebRouter, Budget, WebRouter
from web_router.registry import get_browse_provider_class
from web_router.routing import PriceSnapshot, price_snapshot
from web_router.routing.price_snapshot import pinned_snapshot
from web_router.types import BrowseResponse
from web_router.types_browse import BrowseProgress


@pytest.fixture(autouse=True)
def _browse_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BROWSER_USE_API_KEY", "test-key")


async def test_a_planned_job_is_priced_by_the_snapshot_it_started_under(monkeypatch: pytest.MonkeyPatch) -> None:
    """Its answer, read after the prices change, is metered at those it started under, as its charge was."""
    provider = get_browse_provider_class("browser-use")

    async def started(self: Any, request: Any) -> BrowseProgress:
        return BrowseProgress(job_id="j", state="running")

    polls: list[str] = []

    async def done(self: Any, request: Any, job_id: str) -> BrowseProgress:  # running at the start's own poll
        polls.append(job_id)
        if len(polls) == 1:
            return BrowseProgress(job_id=job_id, state="running")
        return BrowseProgress(
            job_id=job_id, state="completed", response=BrowseResponse(provider="browser-use", task=TASK)
        )

    monkeypatch.setattr(provider, "_abegin", started)
    monkeypatch.setattr(provider, "_afetch", done)
    wr, budget = AsyncWebRouter(router=Measuring(MEASURED)), Budget(max_cost_usd=1.0)
    with price_snapshot(PriceSnapshot(version="v2", overrides={("browse", "browser-use", None): 0.6})):
        plan = await wr.plan(PROMPT, budget=budget, tool="browse")
        job, _, _ = await wr.submit_planned(plan, budget, 0.0)
    assert (await job.aresult()).cost_usd == 0.6 and len(polls) == 2, "answered after the block"


@pytest.mark.parametrize("asynchronous", [False, True])
async def test_a_started_job_is_priced_by_the_snapshot_it_started_under(
    monkeypatch: pytest.MonkeyPatch, asynchronous: bool
) -> None:
    provider, inside = get_browse_provider_class("browser-use"), [True]

    def progress(job_id: str) -> BrowseProgress:
        assert not inside[0], "answered after the block"
        response = BrowseResponse(provider="browser-use", task=TASK)
        return BrowseProgress(job_id=job_id, state="completed", response=response)

    async def astarted(self: Any, request: Any) -> BrowseProgress:
        return BrowseProgress(job_id="j", state="running")

    async def adone(self: Any, request: Any, job_id: str) -> BrowseProgress:
        return progress(job_id)

    monkeypatch.setattr(provider, "_begin", lambda self, request: BrowseProgress(job_id="j", state="running"))
    monkeypatch.setattr(provider, "_fetch", lambda self, request, job_id: progress(job_id))
    monkeypatch.setattr(provider, "_abegin", astarted)
    monkeypatch.setattr(provider, "_afetch", adone)
    with price_snapshot(PriceSnapshot(version="v2", overrides={("browse", "browser-use", None): 0.6})):
        if asynchronous:
            job = await AsyncWebRouter().submit_browse(TASK, provider="browser-use")
        else:
            job = WebRouter().submit_browse(TASK, provider="browser-use")
    inside[0] = False
    with pinned_snapshot(PriceSnapshot(version="v3", overrides={("browse", "browser-use", None): 0.9})):
        answer = (await job.aresult()) if asynchronous else job.result()  # read inside another call
    assert answer.cost_usd == 0.6
