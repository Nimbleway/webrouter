"""How a call that ends abnormally is reported to ``on_result``, and that a failing hook never hides its error."""

from __future__ import annotations

import asyncio

import pytest

from tests.max_extract.conftest import URL, _member, _Recorder
from web_router import AsyncWebRouter, Budget, BudgetExceededError, ProviderError, WebRouter
from web_router.routing import Attempt, AttemptResult, attempt_hooks
from web_router.routing.ledger import Ledger
from web_router.types import ExtractRequest


def _failing_hook(result: AttemptResult) -> None:
    raise RuntimeError("meter down")


async def test_a_cancelled_call_reports_its_attempt_cancelled(members: _Recorder) -> None:
    _member(members, "slow", delay=5.0)
    results: list[AttemptResult] = []
    async with AsyncWebRouter() as wr:
        with attempt_hooks(on_result=results.append):
            task = asyncio.create_task(wr.extract(URL, provider="slow"))
            while not members.started:
                await asyncio.sleep(0.01)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
    assert [(r.id, r.error) for r in results] == [("extract:slow", "CancelledError")]


def test_a_call_that_answers_reports_no_error(members: _Recorder) -> None:
    _member(members, "fast")
    results: list[AttemptResult] = []
    with WebRouter() as wr, attempt_hooks(on_result=results.append):
        wr.extract(URL, provider="fast")
    assert [(r.id, r.error) for r in results] == [("extract:fast", None)]


def test_a_failing_hook_leaves_the_calls_error_raised(members: _Recorder) -> None:
    _member(members, "down", raises=ProviderError("down", "HTTP 500"))
    with WebRouter() as wr, attempt_hooks(on_result=_failing_hook), pytest.raises(ProviderError) as caught:
        wr.extract(URL, provider="down")
    assert any("on_result hook raised RuntimeError: meter down" in note for note in caught.value.__notes__)


async def test_a_failing_hook_leaves_a_cancellation_a_cancellation(members: _Recorder) -> None:
    _member(members, "slow", delay=5.0)
    async with AsyncWebRouter() as wr:
        with attempt_hooks(on_result=_failing_hook):
            task = asyncio.create_task(wr.extract(URL, provider="slow"))
            while not members.started:
                await asyncio.sleep(0.01)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task


def test_a_failing_hook_on_a_call_that_answered_still_raises(members: _Recorder) -> None:
    _member(members, "fast")
    with WebRouter() as wr, attempt_hooks(on_result=_failing_hook), pytest.raises(RuntimeError, match="meter down"):
        wr.extract(URL, provider="fast")


def _closed_with(raised: BaseException, *, failed: str | None = None) -> list[AttemptResult]:
    """What ``on_result`` hears of one admitted extract attempt, ``failed`` with that code or not, when its call
    raises ``raised``."""
    ledger, results = Ledger(Budget()), []
    with attempt_hooks(on_result=results.append):
        assert ledger.admit(Attempt(tool="extract", provider="fast", request=ExtractRequest(urls=[URL])))
        if failed is not None:
            ledger.failed("extract", "fast", failed)
        ledger.close(raised)
    return results


def test_a_router_error_after_the_attempt_answered_is_not_the_attempts() -> None:
    assert [r.error for r in _closed_with(BudgetExceededError({}))] == [None]


def test_a_cancellation_keeps_the_failure_the_attempt_recorded() -> None:
    assert [r.error for r in _closed_with(asyncio.CancelledError(), failed="HTTP 500")] == ["HTTP 500"]
