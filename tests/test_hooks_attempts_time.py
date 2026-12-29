"""Each hook's check on each attempt has its own time, and a check that never ran refuses the call."""

from __future__ import annotations

import asyncio
import threading
import time

import pytest

from tests.routing_helpers import Ranker
from tests.test_hooks_attempts import NoClosed, Sent, sent
from web_router import AsyncWebRouter, Budget, GovernanceUnavailable, PolicyUnavailableError, WebRouter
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


@pytest.mark.parametrize("asynchronous", [False, True])
async def test_a_prompt_check_still_running_refuses_the_plan(
    fake_extract_provider: object, monkeypatch: pytest.MonkeyPatch, asynchronous: bool
) -> None:
    monkeypatch.setattr("web_router.hooks.CHECK_TIMEOUT_S", 0.05)
    ranker, config = Ranker("fake"), {"auto": {"chain": ["fake"]}, "fake": {}}
    with pytest.raises(PolicyUnavailableError, match="no answer within"):
        if asynchronous:
            async with AsyncWebRouter(provider_config=config, router=ranker, hooks=[StallsOnPrompts()]) as router:
                await router.plan("read https://example.com/a", tool="extract")
        else:
            with WebRouter(provider_config=config, router=ranker, hooks=[StallsOnPrompts()]) as router:
                await asyncio.to_thread(router.plan, "read https://example.com/a", tool="extract")
    assert ranker.seen == []


@pytest.mark.parametrize("asynchronous", [False, True])
async def test_a_prompt_check_waits_no_longer_than_the_run_has_left(
    fake_extract_provider: object, asynchronous: bool
) -> None:
    ranker, config = Ranker("fake"), {"auto": {"chain": ["fake"]}, "fake": {}}
    budget, started = Budget(time_limit_s=0.2), time.monotonic()  # well under a check's own 2 s
    with pytest.raises(PolicyUnavailableError, match=r"no answer within 0\.\d+ seconds"):
        if asynchronous:
            async with AsyncWebRouter(provider_config=config, router=ranker, hooks=[StallsOnPrompts()]) as router:
                await router.run("read https://example.com/a", budget=budget, tool="extract")
        else:
            with WebRouter(provider_config=config, router=ranker, hooks=[StallsOnPrompts()]) as router:
                await asyncio.to_thread(router.run, "read https://example.com/a", budget=budget, tool="extract")
    assert time.monotonic() - started < 1
