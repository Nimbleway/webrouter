"""Which event loop a job's policy check runs on, and polls that never wait on another loop's. Offline."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import Coroutine
from typing import Any

import pytest

from tests.hook_helpers import Refuser
from tests.routing_remote_helpers import Canned, canned, loop_thread
from tests.test_hooks_jobs_polls import Answers
from web_router import AsyncWebRouter, PolicyError, PolicyUnavailableError, WebRouter

WAIT_S = 5
"""Longer than any poll here takes: one that would wait forever fails its test instead of holding up the suite."""

HELD_S = 2 * WAIT_S
"""The most a check is held for, so none outlasts its test for good."""


class FirstWaits(Refuser):
    """Holds its first check until ``go``; names in each answer the check that let it through."""

    def __init__(self, end: BaseException | None = None) -> None:
        super().__init__()
        self.end, self.checks, self.go = end, 0, threading.Event()

    async def after_call(self, call: Any, response: dict[str, Any]) -> dict[str, Any]:
        self.checks += 1
        mine, ends = self.checks, time.monotonic() + HELD_S
        while mine == 1 and not self.go.is_set() and time.monotonic() < ends:
            await asyncio.sleep(0.01)
        if mine == 1 and self.end is not None:
            raise self.end
        return {**response, "answer": f"check {mine}"}

    async def checking(self) -> None:
        while not self.checks:
            await asyncio.sleep(0.01)


class Searches(Refuser):
    """Searches with the router it is set on, for each research answer it checks."""

    router: Any

    async def after_call(self, call: Any, response: dict[str, Any]) -> None:
        if call.method == "research":
            await self.router.search("is this allowed?")


def on(loop: asyncio.AbstractEventLoop, work: Coroutine[Any, Any, Any]) -> Any:
    return asyncio.run_coroutine_threadsafe(work, loop).result(WAIT_S)


async def started(job: Any, hook: FirstWaits) -> asyncio.Task[Any]:
    """A poll of ``job`` whose check ``hook`` is holding."""
    poll = asyncio.create_task(job.astatus())
    await hook.checking()
    return poll


@pytest.mark.usefixtures("fake_research_provider")
@pytest.mark.parametrize("before", [True, False], ids=["after-a-search", "first-call"])
async def test_a_hook_may_call_the_async_router_it_is_set_on(before: bool) -> None:
    found = {"results": [{"url": "https://example.com", "title": "t", "content": "c", "score": 1}]}
    server = Canned(body=json.dumps(found).encode(), protocol="HTTP/1.1")  # its connections stay open between calls
    with canned(server) as url:
        tavily, hook = {"api_key": "test-key", "api_base_url": url}, Searches()
        async with AsyncWebRouter("tavily", hooks=[hook], provider_config={"tavily": tavily}) as router:
            hook.router = router
            if before:
                await router.search("one")
            job = await router.submit_research("q", provider="fake")
            assert (await asyncio.wait_for(job.astatus(), WAIT_S)).response is not None
            await router.search("two")
    assert len(server.seen) == 2 + before


@pytest.mark.usefixtures("fake_research_provider")
def test_a_sync_poll_on_the_loop_that_runs_the_check_does_not_wait_for_it() -> None:
    hook = FirstWaits()
    job = WebRouter("fake", hooks=[hook]).submit_research("q")

    async def both() -> tuple[Any, Any]:
        poll = await started(job, hook)
        here = job.status()  # blocks this loop, and so the check it holds
        hook.go.set()
        return here, await poll

    with loop_thread() as loop:
        here, there = on(loop, both())
    assert here.response.answer == there.response.answer == job.progress.response.answer == "check 2"


@pytest.mark.usefixtures("fake_research_provider")
@pytest.mark.parametrize("late", [None, PolicyUnavailableError("down"), asyncio.CancelledError()])
def test_two_loops_that_poll_one_job_each_run_a_check_and_the_first_decision_stands(late: BaseException | None) -> None:
    hook = FirstWaits(late)
    job = WebRouter("fake", hooks=[hook]).submit_research("q")
    with loop_thread() as first, loop_thread() as second:
        poll = asyncio.run_coroutine_threadsafe(job.astatus(), first)
        on(second, hook.checking())
        assert job.progress.response is None
        assert on(second, job.astatus()).response.answer == "check 2"
        assert first in job.gate._tasks  # its check still runs: ending another's must not drop it
        hook.go.set()
        assert poll.result(WAIT_S).response.answer == "check 2"
    assert hook.checks == 2


@pytest.mark.usefixtures("fake_research_provider")
@pytest.mark.parametrize("cancels", [True, False], ids=["cancelled", "abandoned"])
@pytest.mark.parametrize("again", ["loop", "sync"])
def test_a_loop_that_closes_mid_check_leaves_the_answer_to_the_next_poll(cancels: bool, again: str) -> None:
    hook = FirstWaits()
    job = WebRouter("fake", hooks=[hook]).submit_research("q")
    if cancels:
        asyncio.run(started(job, hook))
    else:
        loop = asyncio.new_event_loop()
        loop.run_until_complete(started(job, hook))
        loop.close()
    assert job.progress.response is None and job.state == "completed"

    async def poll() -> Any:
        return await job.astatus() if again == "loop" else job.status()

    with loop_thread() as other:  # a daemon thread, which a poll that never ends does not keep the suite waiting on
        assert on(other, poll()).response.answer == "check 2"
    assert not job.gate._tasks  # the check it closed on included


@pytest.mark.usefixtures("fake_research_provider")
async def test_a_check_that_ends_undecided_after_its_poll_was_cancelled_is_asked_again_at_once() -> None:
    hook = FirstWaits(PolicyUnavailableError("down"))
    job = await AsyncWebRouter("fake", hooks=[hook]).submit_research("q")
    poll = await started(job, hook)
    poll.cancel()
    await asyncio.wait([poll], timeout=WAIT_S)
    hook.go.set()
    await asyncio.sleep(0.05)  # the check ends with no poll to tell
    assert (await asyncio.wait_for(job.astatus(), WAIT_S)).response.answer == "check 2"


@pytest.mark.usefixtures("fake_research_provider")
async def test_a_refusal_is_kept_for_async_polls_without_asking_again() -> None:
    hook = FirstWaits(PolicyError("no"))
    hook.go.set()
    job = await AsyncWebRouter("fake", hooks=[hook]).submit_research("q")
    for poll in (job.astatus, job.aresult):
        with pytest.raises(PolicyError):
            await asyncio.wait_for(poll(), WAIT_S)
    assert hook.checks == 1 and job.progress.response is None


@pytest.mark.usefixtures("fake_research_provider")
def test_polls_that_two_loops_take_in_turns_share_one_check_a_loop() -> None:
    hook = Answers("filtered")
    hook.go.clear()
    job = WebRouter("fake", hooks=[hook]).submit_research("q")
    with loop_thread() as first, loop_thread() as second:
        polls = [asyncio.run_coroutine_threadsafe(job.astatus(), loop) for loop in (first, second) * 3]
        until = time.monotonic() + WAIT_S
        while hook.checks < 2 and time.monotonic() < until:
            time.sleep(0.01)
        hook.go.set()
        assert [poll.result(WAIT_S).response.answer for poll in polls] == ["filtered"] * 6
    assert hook.checks == 2


@pytest.mark.usefixtures("fake_research_provider")
def test_a_job_polled_from_many_loops_keeps_none_of_the_closed_ones() -> None:
    hook = Answers(*[PolicyUnavailableError("down")] * 5, "filtered")
    job = WebRouter("fake", hooks=[hook]).submit_research("q")
    for _ in range(5):
        with pytest.raises(PolicyUnavailableError):
            asyncio.run(job.astatus())
        assert job.awaits_check and not job.gate._tasks
    assert asyncio.run(job.astatus()).response.answer == "filtered"
    assert not job.awaits_check and not job.gate._tasks
