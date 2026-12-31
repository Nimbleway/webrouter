"""A call a finished job's answer can go without: how long the base class lets the answer wait for it.

``_optional`` and ``_aoptional`` are where that wait is set, so that no
provider sets one of its own. Anchor's read of what a task cost is the first
call to go through them; ``tests/providers/test_anchor_browse_cost_stalled.py``
has it against a reply that never ends.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Coroutine
from typing import Any

import pytest

from web_router.constants import MIN_JOB_BUDGET
from web_router.constants_production import OPTIONAL_CALL_WAIT
from web_router.providers import _deadline
from web_router.providers._deadline import _DeadlineMixin, call_deadline, current_deadline

ROOM = 0.5
"""Seconds a slow machine may take between a deadline being set and a call reading what is left of it."""

TOO_LITTLE = MIN_JOB_BUDGET - 0.1
"""Seconds left with which an optional call is no longer made."""


def _left() -> float:
    """What is left of the deadline in force where the call runs: for a sync call, in its own thread."""
    deadline = current_deadline()
    assert deadline is not None, "an optional call runs under a deadline, which holds its requests as well"
    return deadline.left()


async def _aleft() -> float:
    return _left()


@pytest.fixture
def brief(monkeypatch: pytest.MonkeyPatch) -> None:
    """The optional wait, and the least time left for a call, shortened: a late call then costs a test no time."""
    monkeypatch.setattr(_deadline, "OPTIONAL_CALL_WAIT", 0.05)
    monkeypatch.setattr(_deadline, "MIN_JOB_BUDGET", 0.01)


def test_with_no_deadline_in_force_the_call_is_given_the_optional_wait() -> None:
    assert OPTIONAL_CALL_WAIT - ROOM <= _DeadlineMixin()._optional(_left) <= OPTIONAL_CALL_WAIT


def test_under_a_deadline_with_less_left_the_call_is_given_what_is_left() -> None:
    with call_deadline(2.0):
        assert 2.0 - ROOM <= _DeadlineMixin()._optional(_left) <= 2.0


def test_a_deadline_with_more_left_does_not_lengthen_the_wait() -> None:
    with call_deadline(600):
        assert _DeadlineMixin()._optional(_left) <= OPTIONAL_CALL_WAIT


async def test_an_async_call_is_given_the_same_time() -> None:
    assert OPTIONAL_CALL_WAIT - ROOM <= await _DeadlineMixin()._aoptional(_aleft) <= OPTIONAL_CALL_WAIT
    with call_deadline(2.0):
        assert 2.0 - ROOM <= await _DeadlineMixin()._aoptional(_aleft) <= 2.0


def test_with_less_left_than_a_request_in_a_job_is_given_the_call_is_not_made() -> None:
    """It would be started only to be left behind."""
    made: list[bool] = []

    with call_deadline(TOO_LITTLE), pytest.raises(TimeoutError):
        _DeadlineMixin()._optional(lambda: made.append(True))

    assert not made


async def test_an_async_call_there_is_no_time_for_creates_no_coroutine() -> None:
    made: list[bool] = []

    def call() -> Coroutine[Any, Any, float]:
        made.append(True)
        return _aleft()

    with call_deadline(TOO_LITTLE), pytest.raises(TimeoutError):
        await _DeadlineMixin()._aoptional(call)

    assert not made


@pytest.mark.usefixtures("brief")
def test_a_sync_call_that_is_late_is_given_up_and_left_in_a_thread_that_holds_up_no_exit() -> None:
    """Nothing cancels a sync call, so the caller stops waiting for it and it ends by itself."""
    release = threading.Event()
    before = set(threading.enumerate())
    try:
        with pytest.raises(TimeoutError):
            _DeadlineMixin()._optional(lambda: release.wait(30))

        left_behind = set(threading.enumerate()) - before
        assert left_behind, "the call is still going"
        assert all(thread.daemon for thread in left_behind)
    finally:
        release.set()


@pytest.mark.usefixtures("brief")
async def test_an_async_call_that_is_late_is_cancelled() -> None:
    cancelled = asyncio.Event()

    async def never() -> None:
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise

    with pytest.raises(TimeoutError):
        await _DeadlineMixin()._aoptional(never)

    assert cancelled.is_set()


async def test_a_caller_cancelled_just_as_its_async_call_ends_is_cancelled() -> None:
    """The call's answer is there, and its caller has not yet resumed to take it, when the caller is cancelled.

    On Python 3.11 ``asyncio.wait_for`` handed such a caller the answer, as if nothing had cancelled it.
    """
    ended: asyncio.Future[str] = asyncio.get_running_loop().create_future()

    async def call() -> str:
        return await ended

    caller = asyncio.ensure_future(_DeadlineMixin()._aoptional(call))
    for _ in range(2):  # the caller runs up to its wait for the call; so does the call, where it has a task of its own
        await asyncio.sleep(0)
    ended.set_result("a receipt")
    caller.cancel()

    with pytest.raises(asyncio.CancelledError):
        await caller


async def test_a_caller_cancelled_while_its_async_call_is_going_is_cancelled_and_so_is_the_call() -> None:
    cancelled = asyncio.Event()

    async def never() -> None:
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise

    caller = asyncio.ensure_future(_DeadlineMixin()._aoptional(never))
    await asyncio.sleep(0)
    caller.cancel()

    with pytest.raises(asyncio.CancelledError):
        await caller
    assert cancelled.is_set()


def test_what_the_call_returns_or_raises_is_the_callers() -> None:
    assert _DeadlineMixin()._optional(lambda: "a receipt") == "a receipt"
    with pytest.raises(KeyError):
        _DeadlineMixin()._optional(lambda: {}["missing"])


async def test_what_an_async_call_returns_or_raises_is_the_callers() -> None:
    async def fails() -> None:
        raise KeyError("missing")

    with pytest.raises(KeyError):
        await _DeadlineMixin()._aoptional(fails)
