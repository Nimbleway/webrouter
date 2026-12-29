"""Each hook's check on each attempt has its own time, and a check that never ran refuses the call."""

from __future__ import annotations

import asyncio
import threading
import time
from typing import Any

import pytest

from tests.routing_helpers import Ranker
from tests.test_hooks_attempts import NoClosed, Sent, sent
from web_router import AsyncWebRouter, Budget, GovernanceUnavailable, PolicyUnavailableError, WebRouter, hooks_attempts
from web_router.hooks import PolicyCall
from web_router.routing import isolated_check

__all__ = ["sent"]  # the shared fixture


class Slow(NoClosed):
    """Answers after ``delay`` seconds, allowing the call."""

    def __init__(self, delay: float, *, fail_open: bool = False) -> None:
        super().__init__(fail_open=fail_open)
        self.delay = delay

    async def before_call(self, call: PolicyCall) -> None:
        await asyncio.sleep(self.delay)


@pytest.mark.parametrize("fail_open", [False, True])
def test_a_check_still_running_counts_as_no_answer(
    sent: Sent, monkeypatch: pytest.MonkeyPatch, fail_open: bool, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(isolated_check, "CHECK_TIMEOUT_S", 0.05)
    with WebRouter("open", hooks=[Slow(1, fail_open=fail_open)]) as router:
        if not fail_open:
            with pytest.raises(PolicyUnavailableError, match="did not answer"):
                router.search("q")
            assert sent.to == []
            return
        assert router.search("q").provider == "open"
    assert "did not answer, so the call goes through" in caplog.text


def test_each_hook_gets_its_own_time(sent: Sent, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(isolated_check, "CHECK_TIMEOUT_S", 0.3)
    with WebRouter("open", hooks=[Slow(0.2), Slow(0.2)]) as router:  # 0.4 s together, 0.2 s each
        assert router.search("q").provider == "open"


def test_a_slow_hook_that_fails_open_does_not_refuse_for_another(
    sent: Sent, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(isolated_check, "CHECK_TIMEOUT_S", 0.05)
    with WebRouter("open", hooks=[NoClosed(), Slow(1, fail_open=True)]) as router:
        assert router.search("q").provider == "open"
    assert "did not answer, so the call goes through" in caplog.text


def test_a_check_that_never_ran_refuses_the_call_even_failing_open(sent: Sent, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(isolated_check, "_PLACES", threading.Semaphore(0))  # every place taken
    router = WebRouter("open", hooks=[NoClosed(fail_open=True)])
    with router, pytest.raises(GovernanceUnavailable) as raised:
        router.search("q")
    assert not isinstance(raised.value, PolicyUnavailableError)
    assert sent.to == []


class StallsOnPrompts(NoClosed):
    """Never answers a ``plan()`` prompt's check; allows everything else."""

    async def before_call(self, call: PolicyCall) -> None:
        if "prompt" in call.data:
            await asyncio.Event().wait()


class BlocksOnPrompts(NoClosed):
    """Holds its thread for half a second on a ``plan()`` prompt's check, then allows it; allows everything else."""

    async def before_call(self, call: PolicyCall) -> None:
        if "prompt" in call.data:
            time.sleep(0.5)  # blocks the loop it runs on, as a sync client would


async def _plan(asynchronous: bool, hook: NoClosed, ranker: Ranker, **run: Any) -> None:
    """A ``plan()``, or a ``run()`` when ``run`` holds its options, of one extract, sync or async."""
    config, method = {"auto": {"chain": ["fake"]}, "fake": {}}, "run" if run else "plan"
    if asynchronous:
        async with AsyncWebRouter(provider_config=config, router=ranker, hooks=[hook]) as router:
            await getattr(router, method)("read https://example.com/a", tool="extract", **run)
    else:
        with WebRouter(provider_config=config, router=ranker, hooks=[hook]) as router:
            await asyncio.to_thread(getattr(router, method), "read https://example.com/a", tool="extract", **run)


@pytest.mark.parametrize("asynchronous", [False, True])
async def test_a_prompt_check_still_running_refuses_the_plan(
    fake_extract_provider: object, monkeypatch: pytest.MonkeyPatch, asynchronous: bool
) -> None:
    monkeypatch.setattr(hooks_attempts, "CHECK_TIMEOUT_S", 0.05)
    ranker = Ranker("fake")
    with pytest.raises(PolicyUnavailableError, match="no answer within"):
        await _plan(asynchronous, StallsOnPrompts(), ranker)
    assert ranker.seen == []


@pytest.mark.parametrize("asynchronous", [False, True])
@pytest.mark.parametrize("fail_open", [False, True])
async def test_a_prompt_check_that_blocks_its_thread_holds_the_plan_no_longer_than_its_time(
    fake_extract_provider: object,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    asynchronous: bool,
    fail_open: bool,
) -> None:
    monkeypatch.setattr(hooks_attempts, "CHECK_TIMEOUT_S", 0.05)
    ranker, started = Ranker("fake"), time.monotonic()
    if fail_open:
        await _plan(asynchronous, BlocksOnPrompts(fail_open=True), ranker)
        assert ranker.seen and "no answer within 0.05 seconds" in caplog.text
    else:
        with pytest.raises(PolicyUnavailableError, match=r"no answer within 0\.05 seconds"):
            await _plan(asynchronous, BlocksOnPrompts(), ranker)
        assert ranker.seen == []
    assert time.monotonic() - started < 0.4  # not the half second the hook holds its thread


@pytest.mark.parametrize("asynchronous", [False, True])
async def test_a_prompt_check_waits_no_longer_than_the_run_has_left(
    fake_extract_provider: object, asynchronous: bool
) -> None:
    budget, started = Budget(time_limit_s=0.2), time.monotonic()  # well under a check's own 2 s
    with pytest.raises(PolicyUnavailableError, match=r"no answer within 0\.\d+ seconds"):
        await _plan(asynchronous, StallsOnPrompts(), Ranker("fake"), budget=budget)
    assert time.monotonic() - started < 1


async def test_an_async_plan_waits_for_its_prompt_check_without_blocking_the_loop(
    fake_extract_provider: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hooks_attempts, "CHECK_TIMEOUT_S", 0.3)
    ticks = 0

    async def tick() -> None:
        nonlocal ticks
        while True:
            await asyncio.sleep(0.01)
            ticks += 1

    ticker = asyncio.create_task(tick())
    with pytest.raises(PolicyUnavailableError):
        await _plan(True, StallsOnPrompts(), Ranker("fake"))
    ticker.cancel()
    assert ticks >= 10  # the loop ran on while the check waited


class SlowToRead(NoClosed):
    """Takes 0.3 s over each response it reads."""

    async def after_call(self, call: PolicyCall, response: dict[str, Any]) -> dict[str, Any] | None:
        await asyncio.sleep(0.3)
        return None


@pytest.mark.parametrize("asynchronous", [False, True])
async def test_a_result_check_is_not_cut_short_by_the_runs_time_limit(
    fake_extract_provider: object, asynchronous: bool
) -> None:
    started = time.monotonic()
    await _plan(asynchronous, SlowToRead(), Ranker("fake"), budget=Budget(time_limit_s=0.05))  # the answer comes back
    assert time.monotonic() - started >= 0.3
