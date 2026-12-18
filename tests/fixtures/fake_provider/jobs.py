"""The fake vendor's job providers: research and browse, each a submission the vendor accepts, polls and cancels.

A submission's step decides the job's lifecycle (``Step.ok(polls=2)`` reports running twice, then completes;
``job_fails`` ends it failed). Every submit, poll and cancel is its own booked call (``research.submit``,
``research.poll``, ``research.cancel``), so each can be scripted to fail, stall or lose its answer too. A job
the vendor accepted exists in :attr:`FakeVendor.jobs` even when the submission's answer was lost.
"""

from __future__ import annotations

from typing import Any, Generic, TypeVar

from tests.fixtures.fake_provider.providers import Served, page_url
from tests.fixtures.fake_provider.vendor import FakeJob

from web_router.providers.base import BrowseProvider, ResearchProvider
from web_router.types import (
    BROWSE_PARAMETERS,
    RESEARCH_PARAMETERS,
    BrowseRequest,
    BrowseResponse,
    Citation,
    JobState,
    ResearchProgress,
    ResearchRequest,
    ResearchResponse,
)
from web_router.types_browse import BrowseProgress

_ProgressT = TypeVar("_ProgressT", ResearchProgress, BrowseProgress)


class _Jobs(Served, Generic[_ProgressT]):
    """Submit, poll and cancel against the vendor, for whichever job method :attr:`kind` names."""

    kind: str

    def _subject(self, request: Any) -> str:
        raise NotImplementedError

    def _finished(self, request: Any, job: FakeJob) -> _ProgressT:
        raise NotImplementedError

    def _progress(self, job_id: str, state: JobState, detail: str | None = None) -> _ProgressT:
        raise NotImplementedError

    def _report(self, request: Any, job: FakeJob) -> _ProgressT:
        if job.cancelled:
            return self._progress(job.job_id, "cancelled")
        if job.polled < job.polls:
            return self._progress(job.job_id, "running", f"poll {job.polled} of {job.polls}")
        if job.fails_with is not None:
            return self._progress(job.job_id, "failed", job.fails_with)
        return self._finished(request, job)

    def _start(self, request: Any) -> _ProgressT:
        subject = self._subject(request)
        call = self.vendor.serve(self.name, f"{self.kind}.submit", self.api_key, subject, self.vendor.open_job)
        return self._report(request, self.vendor.jobs[call.attempt_id])

    async def _astart(self, request: Any) -> _ProgressT:
        subject = self._subject(request)
        call = await self.vendor.aserve(self.name, f"{self.kind}.submit", self.api_key, subject, self.vendor.open_job)
        return self._report(request, self.vendor.jobs[call.attempt_id])

    def _fetch(self, request: Any, job_id: str) -> _ProgressT:
        self._serve(f"{self.kind}.poll", job_id)
        return self._polled(request, job_id)

    async def _afetch(self, request: Any, job_id: str) -> _ProgressT:
        await self._aserve(f"{self.kind}.poll", job_id)
        return self._polled(request, job_id)

    def _polled(self, request: Any, job_id: str) -> _ProgressT:
        job = self.vendor.jobs[job_id]
        job.polled += 1
        return self._report(request, job)

    def _cancel(self, job_id: str) -> bool:
        self._serve(f"{self.kind}.cancel", job_id)
        self.vendor.jobs[job_id].cancelled = True
        return True


class FakeResearch(_Jobs[ResearchProgress], ResearchProvider):
    kind = "research"
    supported_parameters = RESEARCH_PARAMETERS

    def _subject(self, request: ResearchRequest) -> str:
        return request.query

    def _progress(self, job_id: str, state: JobState, detail: str | None = None) -> ResearchProgress:
        return ResearchProgress(job_id=job_id, state=state, detail=detail)

    def _finished(self, request: ResearchRequest, job: FakeJob) -> ResearchProgress:
        response = ResearchResponse(
            provider=self.name,
            query=request.query,
            answer=f"{self.name} researched {request.query}",
            citations=[Citation(url=page_url(self.name, job.job_id), title=self.name)],
            request_id=job.job_id,
            cost_usd=job.charge_usd,
            cost_source="reported",
        )
        return ResearchProgress(job_id=job.job_id, state="completed", response=response)


class FakeBrowse(_Jobs[BrowseProgress], BrowseProvider):
    kind = "browse"
    supported_parameters = BROWSE_PARAMETERS

    def _subject(self, request: BrowseRequest) -> str:
        return request.task

    def _progress(self, job_id: str, state: JobState, detail: str | None = None) -> BrowseProgress:
        return BrowseProgress(job_id=job_id, state=state, detail=detail)

    def _finished(self, request: BrowseRequest, job: FakeJob) -> BrowseProgress:
        response = BrowseResponse(
            provider=self.name,
            task=request.task,
            answer=f"{self.name} did {request.task}",
            request_id=job.job_id,
            cost_usd=job.charge_usd,
            cost_source="reported",
        )
        return BrowseProgress(job_id=job.job_id, state="completed", response=response)
