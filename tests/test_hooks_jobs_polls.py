"""A job's one policy check when its polls overlap, repeat, are cancelled or get no decision. Offline: the fakes."""

from __future__ import annotations

import asyncio
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest

from tests.hook_helpers import Refuser
from tests.spend_helpers import Kept
from web_router import AsyncWebRouter, Budget, PolicyError, PolicyUnavailableError, WebRouter
from web_router.types import ResearchProgress, ResearchResponse


class Answers:
    """Ends each check of an answer as ``ends`` says in turn, the last one repeated; may hold a check until ``go``."""

    def __init__(self, *ends: Any, fail_open: bool = False) -> None:
        self.ends, self.fail_open, self.checks = ends, fail_open, 0
        self.go, self.checking = threading.Event(), threading.Event()
        self.go.set()

    async def before_call(self, call: Any) -> None: ...

    async def after_call(self, call: Any, response: dict[str, Any]) -> dict[str, Any]:
        self.checks += 1
        self.checking.set()
        await asyncio.to_thread(self.go.wait, 5)
        end = self.ends[min(self.checks, len(self.ends)) - 1]
        if isinstance(end, BaseException):
            raise end
        return {**response, "answer": end}


@pytest.fixture(autouse=True)
def pending(fake_research_provider: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """The fake run answers on its first poll, not inside the request that starts it."""
    monkeypatch.setattr(fake_research_provider, "polls_before_done", 1)


@pytest.fixture
def polled(fake_research_provider: Any, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The job id of every poll the backend got."""
    log, real = [], fake_research_provider.poll
    monkeypatch.setattr(
        fake_research_provider, "poll", lambda self, sent, job_id: log.append(job_id) or real(self, sent, job_id)
    )
    return log


async def test_polls_on_threads_share_one_check_and_so_do_polls_on_one_loop() -> None:
    hook = Answers("filtered")
    hook.go.clear()
    job = WebRouter("fake", hooks=[hook]).submit_research("q")
    with ThreadPoolExecutor(2) as threads:
        sync = [threads.submit(job.status) for _ in range(2)]
        await asyncio.to_thread(hook.checking.wait, 5)
        polls = [asyncio.create_task(job.astatus()) for _ in range(2)]
        await asyncio.sleep(0.05)
        assert job.progress.response is None, "nothing shows while the hook decides"
        polls[0].cancel()
        await asyncio.sleep(0)
        hook.go.set()
        assert (await polls[1]).response.answer == "filtered"
        assert [(await asyncio.wrap_future(poll)).response.answer for poll in sync] == ["filtered"] * 2
    assert polls[0].cancelled() and hook.checks == 2, "one for the threads, one for the loop"


def test_a_refusal_is_kept_without_polling_or_asking_again(polled: list[str]) -> None:
    hook = Answers(PolicyError("no"), "let through")
    job = WebRouter("fake", hooks=[hook]).submit_research("q")
    frames = []
    for poll in (job.status, job.status, job.result, job.result):
        with pytest.raises(PolicyError) as refused:
            poll()
        frames.append(len(traceback.extract_tb(refused.value.__traceback__)))
    assert len(polled) == hook.checks == 1 and job.progress.response is None
    assert frames[0] == frames[1] and frames[2] == frames[3], "no poll keeps an earlier one's frames"
    assert job.cancel() is False, "the run is over"


@pytest.mark.parametrize("end", [PolicyUnavailableError("down"), ValueError("a bug"), asyncio.CancelledError()])
def test_a_check_that_decides_nothing_is_asked_again_on_the_next_poll(end: BaseException, polled: list[str]) -> None:
    hook = Answers(end, "filtered")
    job = WebRouter("fake", hooks=[hook]).submit_research("q")
    with pytest.raises(PolicyUnavailableError if isinstance(end, asyncio.CancelledError) else type(end)) as raised:
        job.result()
    if isinstance(end, ValueError):
        assert "after_call" in [frame.name for frame in raised.traceback], "a hook's own bug shows where it is"
    assert job.progress.response is None and job.state == "completed"
    assert job.status().response is job.progress.response is not None
    assert len(polled) == 1 and hook.checks == 2


async def test_a_second_poll_that_brings_the_answer_does_not_replace_the_metered_one(monkeypatch: Any) -> None:
    hook = Answers(PolicyUnavailableError("down"), "filtered")
    job = await AsyncWebRouter("fake", hooks=[hook]).submit_research("q")
    real, both = job._provider.apoll, asyncio.Event()

    async def apoll(request: Any, job_id: str) -> Any:
        await both.wait()
        return await real(request, job_id)

    monkeypatch.setattr(job._provider, "apoll", apoll)
    polls = [asyncio.create_task(job.astatus()) for _ in range(2)]
    await asyncio.sleep(0)
    both.set()
    await asyncio.gather(*polls, return_exceptions=True)
    assert (await job.aresult()).elapsed_s is not None


def test_a_hook_that_fails_open_lets_the_answer_through() -> None:
    job = WebRouter("fake", hooks=[Answers(PolicyUnavailableError("down"), fail_open=True)]).submit_research("q")
    plain = WebRouter("fake").submit_research("q")
    assert job.result().answer == plain.result().answer


async def test_a_slow_poll_that_saw_the_run_going_does_not_reopen_a_refused_one(monkeypatch: Any) -> None:
    job = await AsyncWebRouter("fake", hooks=[Answers(PolicyError("no"))]).submit_research("q")
    before = job.progress
    with pytest.raises(PolicyError):
        await job.astatus()
    job._progress = job._stamped(before)  # what the slow poll does when it ends
    assert job.state == "completed" and job.progress.response is None


async def test_the_answer_a_job_keeps_stays_the_same_object_on_later_polls() -> None:
    router = WebRouter("fake", hooks=[Answers("filtered")])
    with router.budget(Budget(time_limit_s=60)):
        job = router.submit_research("q")
    answer = job.result()
    assert answer.decision is not None, "result() puts the job's decision on the answer it keeps"
    assert job.status().response is answer and job.result() is answer
    assert (await job.astatus()).response is answer


def test_two_threads_that_both_bring_an_answer_meter_and_check_the_same_one(monkeypatch: Any) -> None:
    router, kept, both = WebRouter("fake", hooks=[Refuser()]), Kept(), threading.Barrier(2)
    router.log_spend(kept)
    job = router.submit_research("q")
    real, stamp = job._provider.poll, job.stamp

    def poll(request: Any, job_id: str) -> Any:
        progress = real(request, job_id)
        both.wait(5)
        return progress

    def slow(response: Any) -> Any:
        time.sleep(0.1)  # the other thread's answer arrives meanwhile
        return stamp(response)

    monkeypatch.setattr(job._provider, "poll", poll)
    job.stamp = slow
    with ThreadPoolExecutor(2) as threads:
        first, second = threads.map(lambda _: job.status().response, range(2))
    assert first is second and first.elapsed_s is not None and len(kept.entries) == 1


def test_a_check_runs_on_a_thread_that_does_not_hold_up_the_exit() -> None:
    seen: list[bool] = []

    class Watches(Refuser):
        async def after_call(self, call: Any, response: dict[str, Any]) -> None:
            seen.append(threading.current_thread().daemon)

    WebRouter("fake", hooks=[Watches()]).submit_research("q").result()
    assert seen == [True]


def test_a_running_jobs_note_is_not_shown_and_a_failed_runs_reason_is(
    fake_research_provider: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    states = iter(["running", "failed", "completed", "completed"])
    router, answer = (
        WebRouter("fake", hooks=[Answers("filtered")]),
        ResearchResponse(provider="fake", query="q", answer="a"),
    )

    def poll(self: Any, sent: Any, job_id: str) -> ResearchProgress:
        state = next(states)
        return ResearchProgress(
            job_id=job_id, state=state, detail="why", response=answer if state == "completed" else None
        )

    monkeypatch.setattr(fake_research_provider, "poll", poll)
    job, refused = router.submit_research("q"), WebRouter("fake", hooks=[Refuser(word="answer")]).submit_research("q")
    assert (job.status().detail, job.status().detail) == (None, "why")
    assert router.submit_research("q").status().detail is None, "an answer that passed says nothing of the note"
    with pytest.raises(PolicyError):
        refused.status()
    assert refused.progress.detail is None
