"""Reattaching to a run an earlier router started: polled and cancelled by id on its account, never restarted."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from web_router import AsyncWebRouter, ProviderError, ReattachUnsupportedError, WebRouter
from web_router.providers.base import BrowseProvider, ResearchProvider
from web_router.registry import (
    register_browse_provider,
    register_research_provider,
    unregister_browse_provider,
    unregister_research_provider,
)
from web_router.types import (
    BROWSE_PARAMETERS,
    RESEARCH_PARAMETERS,
    BrowseRequest,
    BrowseResponse,
    ResearchProgress,
    ResearchRequest,
    ResearchResponse,
)
from web_router.types_browse import BrowseProgress

# The vendor's side: runs it holds, keyed by the account that started them, so a later router finds them by id.
RUNS: dict[tuple[str, str], dict[str, Any]] = {}
STARTS: list[str] = []


class _Backend:
    """A vendor account: what the fake backends share, so a fresh instance sees runs an earlier one started."""

    def __init__(self, *, account: str = "acct-a", **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.account = account

    def _open(self, job_id: str) -> None:
        STARTS.append(job_id)
        RUNS[(self.account, job_id)] = {"polls": 0, "state": "running"}

    def _run(self, job_id: str) -> dict[str, Any]:
        run = RUNS.get((self.account, job_id))
        if run is None:
            raise LookupError(f"no run {job_id} on this account")
        run["polls"] += 1
        if run["state"] == "running" and run["polls"] > 1:
            run["state"] = "completed"
        return run

    def _cancel(self, job_id: str) -> bool:
        self._run(job_id)["state"] = "cancelled"
        return True

    async def _acancel(self, job_id: str) -> bool:
        return self._cancel(job_id)


class AccountResearch(_Backend, ResearchProvider):
    name = "fake-account"
    supported_parameters = RESEARCH_PARAMETERS

    def _start(self, request: ResearchRequest) -> ResearchProgress:
        self._open("run-1")
        return ResearchProgress(job_id="run-1", state="running")

    async def _astart(self, request: ResearchRequest) -> ResearchProgress:
        return self._start(request)

    def _fetch(self, request: ResearchRequest, job_id: str) -> ResearchProgress:
        state = self._run(job_id)["state"]
        response = None
        if state == "completed":
            structured = {"ok": True} if request.output_schema else None
            response = ResearchResponse(provider=self.name, query=request.query, answer="done", structured=structured)
        return ResearchProgress(job_id=job_id, state=state, response=response)


class AccountBrowse(_Backend, BrowseProvider):
    name = "fake-account"
    supported_parameters = BROWSE_PARAMETERS

    def _start(self, request: BrowseRequest) -> BrowseProgress:
        self._open("task-1")
        return BrowseProgress(job_id="task-1", state="running")

    async def _astart(self, request: BrowseRequest) -> BrowseProgress:
        return self._start(request)

    def _fetch(self, request: BrowseRequest, job_id: str) -> BrowseProgress:
        state = self._run(job_id)["state"]
        done = state == "completed"
        response = BrowseResponse(provider=self.name, task=request.task, answer="done") if done else None
        return BrowseProgress(job_id=job_id, state=state, response=response)


@pytest.fixture(autouse=True)
def backends() -> Iterator[None]:
    register_research_provider("fake-account", AccountResearch)
    register_browse_provider("fake-account", AccountBrowse)
    RUNS.clear()
    STARTS.clear()
    yield
    unregister_research_provider("fake-account")
    unregister_browse_provider("fake-account")


def _router(account: str = "acct-a") -> WebRouter:
    return WebRouter(provider_config={"fake-account": {"account": account}}, use_environment=False)


def test_a_rebuilt_router_polls_the_run_to_its_answer_without_starting_it_again() -> None:
    schema = {"type": "object"}
    with _router() as first:
        job_id = first.submit_research("q", provider="fake-account", output_schema=schema).job_id
    with _router() as second:
        job = second.reattach_research(job_id, "q", provider="fake-account", output_schema=schema)
        assert job.state == "running"
        response = job.result(timeout=5)
    assert response.structured == {"ok": True}  # the request it was given is the one its answer is read with
    assert STARTS == ["run-1"]


def test_a_rebuilt_router_cancels_the_run() -> None:
    with _router() as first:
        job_id = first.submit_browse("t", provider="fake-account").job_id
    with _router() as second:
        job = second.reattach_browse(job_id, "t", provider="fake-account")
        assert job.cancel() is True
        assert job.status().state == "cancelled"
    assert STARTS == ["task-1"]


def test_another_account_cannot_reach_the_run() -> None:
    with _router("acct-a") as first:
        job_id = first.submit_research("q", provider="fake-account").job_id
    with _router("acct-b") as other, pytest.raises(ProviderError, match="no run run-1"):
        other.reattach_research(job_id, "q", provider="fake-account")


async def test_the_async_router_reattaches_too() -> None:
    with _router() as first:
        research_id = first.submit_research("q", provider="fake-account").job_id
        browse_id = first.submit_browse("t", provider="fake-account").job_id
    async with AsyncWebRouter(provider_config={"fake-account": {"account": "acct-a"}}) as second:
        research = await second.reattach_research(research_id, "q", provider="fake-account")
        browse = await second.reattach_browse(browse_id, "t", provider="fake-account")
        assert (await research.aresult(timeout=5)).answer == "done"
        assert await browse.acancel() is True
    assert STARTS == ["run-1", "task-1"]


def test_a_backend_that_tracks_no_runs_refuses_before_any_request() -> None:
    AccountResearch.resumable = False
    try:
        with (
            _router() as router,
            pytest.raises(ReattachUnsupportedError, match=r"answers inside the request.*Nothing was started") as raised,
        ):
            router.reattach_research("run-1", "q", provider="fake-account")
    finally:
        AccountResearch.resumable = True
    assert (raised.value.provider, raised.value.job_id) == ("fake-account", "run-1")
    assert RUNS == {} and STARTS == []
