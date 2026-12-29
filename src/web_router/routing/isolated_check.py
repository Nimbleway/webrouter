"""Makes an ``admit`` hook of a check that runs apart from the call it decides on.

Experimental. For a check that is slow, async or must not change the request; a
plain ``admit`` stays on the caller's thread and never comes through here.
Each question runs on a daemon thread of its own, on a deep copy of the
attempt, in an empty context: no hook, deadline, budget or price snapshot of
the call reaches it. The call waits for each answer at most
:data:`~web_router.constants_checks.CHECK_TIMEOUT_S`, or until its own deadline
when that is nearer, and an async caller's event loop waits with it.

An async check runs on an event loop of its own for each question, closed after
it. So it creates its async client inside the check, or uses a synchronous
client, which can be shared between questions.

An async check is cancelled when its time is up; work it handed to a thread is
not. Nor is a sync check: either runs on, its late answer is ignored, and it
gives its place back when it ends. So a check should have no side effects. One
still running does not hold up the interpreter's exit, unless it started a
thread pool of its own.
"""

from __future__ import annotations

import asyncio
import inspect
import threading
from collections.abc import Awaitable, Callable
from concurrent.futures import Future, wait
from contextvars import Context
from copy import deepcopy
from functools import partial
from time import monotonic
from typing import TYPE_CHECKING, Any, TypeVar

from web_router.constants_checks import (
    CHECK_OUTLASTED_CALL,
    CHECK_THREAD_NAME,
    CHECK_TIMED_OUT,
    CHECK_TIMEOUT_S,
    CHECKS_AT_ONCE,
    CHECKS_FULL,
)
from web_router.providers._deadline import current_deadline
from web_router.routing.admit_answer import CallEndedError, CheckTimedOutError, Deny, unavailable

if TYPE_CHECKING:
    from web_router.routing.attempts import Attempt

Check = Callable[["Attempt"], "bool | Deny | Awaitable[bool | Deny]"]
"""Answers as ``admit`` does, directly or with an awaitable."""

_PLACES = threading.BoundedSemaphore(CHECKS_AT_ONCE)
_S = TypeVar("_S")


def isolated(check: Check) -> Callable[[Attempt], bool | Deny]:
    """An ``admit`` hook that asks ``check`` apart from the call: ``attempt_hooks(admit=isolated(check))``.

    The call stops with :class:`~web_router.GovernanceUnavailable` when ``check``
    gives no answer in time, or when too many are already running to start it. When
    the call's own deadline is what ran out, it raises
    :class:`~web_router.DeadlineExceededError` instead, and an extract that has read
    some pages returns them.
    """

    def admit(attempt: Attempt) -> bool | Deny:
        deadline = current_deadline()
        own = monotonic() + CHECK_TIMEOUT_S
        until = own if deadline is None else min(own, deadline.at)
        answer = within(check, attempt, until, partial(unavailable, attempt))
        if answer is not None:
            decided: bool | Deny = answer.result()
            return decided
        if deadline is not None and deadline.at <= own:
            raise CallEndedError(attempt.provider, deadline, CHECK_OUTLASTED_CALL.format(attempt=attempt.id))
        raise unavailable(attempt, CHECK_TIMED_OUT.format(seconds=CHECK_TIMEOUT_S), CheckTimedOutError)

    return admit


def within(
    check: Callable[[_S], Any], subject: _S, until: float, fail: Callable[[str], Exception]
) -> Future[Any] | None:
    """``check(subject)`` asked as this module says, its future when it answered before ``until`` on the monotonic
    clock, else ``None``.

    Raises:
        Exception: ``fail(detail)``, when too many checks are already running to start it.
    """
    future = _started(check, subject, until, fail)
    answered = wait([future], timeout=max(0.0, until - monotonic())).done  # copying the subject took some
    return future if answered and monotonic() < until else None


def _started(check: Callable[[_S], Any], subject: _S, until: float, fail: Callable[[str], Exception]) -> Future[Any]:
    """``check`` running on a copy of ``subject``; an async one is cancelled at ``until``, on the monotonic clock."""
    if not _PLACES.acquire(blocking=False):
        raise fail(CHECKS_FULL)
    future: Future[Any] = Future()
    try:
        args = (future, check, deepcopy(subject), until, fail)
        threading.Thread(target=_run, args=args, name=CHECK_THREAD_NAME, daemon=True).start()
    except BaseException:  # an option that cannot be copied, or no thread to be had: the check never ran
        _PLACES.release()
        raise
    return future


def _run(
    future: Future[Any], check: Callable[[_S], Any], subject: _S, until: float, fail: Callable[[str], Exception]
) -> None:
    answer: Any = None
    error: Exception | None = None
    try:
        answer = Context().run(_answer, check, subject, until)
    except Exception as exc:
        error = exc
    except BaseException as exc:  # a SystemExit or a cancellation of the check's own must not become the call's
        error = fail(type(exc).__name__)
    _PLACES.release()  # before the answer is heard, so the next check finds the place free
    if error is None:
        future.set_result(answer)
    else:
        future.set_exception(error)


def _answer(check: Callable[[_S], Any], subject: _S, until: float) -> Any:
    answer = check(subject)
    return asyncio.run(asyncio.wait_for(answer, until - monotonic())) if inspect.isawaitable(answer) else answer
