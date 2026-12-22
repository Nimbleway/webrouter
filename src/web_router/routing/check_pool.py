"""Runs an ``admit`` hook or a check apart from the call it decides on: a copy of the attempt, a clean context, a limit.

A check runs on a thread of its own, on a deep copy of the attempt, in an empty
context: no hook, deadline, budget or price snapshot of the call reaches it, so
one that outlives its time can neither change the call nor charge it. The call
stops waiting after :data:`~web_router.constants_checks.CHECK_TIMEOUT_S`, or at
its own deadline when that is nearer. An async check runs on an event loop of
its own and is cancelled then; a sync one cannot be, so it runs on, unheard,
and holds its place until it ends. With no place free, a check is not started
and fails at once.
"""

from __future__ import annotations

import asyncio
import inspect
import threading
from collections.abc import Awaitable, Callable
from concurrent.futures import Future, wait
from contextvars import Context
from copy import deepcopy
from typing import TYPE_CHECKING, Any

from web_router.constants_checks import (
    CHECK_POOL_FULL,
    CHECK_THREAD_NAME,
    CHECK_TIMED_OUT,
    CHECK_TIMEOUT_S,
    ENFORCING_CHECKS,
    SHADOW_CHECKS,
)
from web_router.constants_errors import MSG_GOVERNANCE_UNAVAILABLE
from web_router.exceptions_governance import GovernanceUnavailable
from web_router.providers._deadline import current_deadline

if TYPE_CHECKING:
    from web_router.routing.attempts import Attempt

Check = Callable[["Attempt"], Any]
"""Asked about one attempt; it answers directly, or with an awaitable of its answer."""


def unavailable(attempt: Attempt, detail: str) -> GovernanceUnavailable:
    """The error for a check that gave no valid decision on ``attempt``, saying why in ``detail``."""
    return GovernanceUnavailable(MSG_GOVERNANCE_UNAVAILABLE.format(attempt=attempt.id, detail=detail))


class CheckPool:
    """At most ``size`` checks running at once, each on a daemon thread, so one that hangs never holds up an exit."""

    def __init__(self, size: int) -> None:
        self._places = threading.BoundedSemaphore(size)

    def start(self, check: Check, attempt: Attempt, seconds: float) -> Future[Any]:
        """Start ``check`` on a copy of ``attempt``, or fail the future at once when no place is free."""
        future: Future[Any] = Future()
        if not self._places.acquire(blocking=False):
            future.set_exception(unavailable(attempt, CHECK_POOL_FULL))
            return future
        try:
            args = (future, check, deepcopy(attempt), seconds)
            threading.Thread(target=self._run, args=args, name=CHECK_THREAD_NAME, daemon=True).start()
        except Exception as exc:  # an option that cannot be copied, or no thread to be had: the check never ran
            self._places.release()
            future.set_exception(exc)
        return future

    def _run(self, future: Future[Any], check: Check, attempt: Attempt, seconds: float) -> None:
        answer, error = None, None
        try:
            answer = Context().run(_answer, check, attempt, seconds)
        except Exception as exc:
            error = exc
        except BaseException as exc:  # a SystemExit or a cancellation of the check's own must not become the call's
            error = unavailable(attempt, type(exc).__name__)
        self._places.release()  # before the answer is heard, so the next check finds the place free
        if error is None:
            future.set_result(answer)
        else:
            future.set_exception(error)


_ENFORCING = CheckPool(ENFORCING_CHECKS)
_SHADOW = CheckPool(SHADOW_CHECKS)


def ask(check: Check, attempt: Attempt) -> Any:
    """``check``'s answer on ``attempt``, or what it raised.

    Raises:
        GovernanceUnavailable: when it gave none in time, or no place was free to run it.
    """
    seconds = _allowed()
    future = _ENFORCING.start(check, attempt, seconds)
    if not wait([future], timeout=seconds).done:
        raise unavailable(attempt, CHECK_TIMED_OUT.format(seconds=seconds))
    return future.result()


def shadow(check: Check, attempt: Attempt) -> Future[Any]:
    """Start ``check`` for the record only: nothing waits for it, and its places are its own.

    Never raises. With no place free, the future already holds the :class:`~web_router.GovernanceUnavailable`.
    """
    return _SHADOW.start(check, attempt, _allowed())


def _allowed() -> float:
    deadline = current_deadline()
    return CHECK_TIMEOUT_S if deadline is None else max(0.0, min(CHECK_TIMEOUT_S, deadline.left()))


def _answer(check: Check, attempt: Attempt, seconds: float) -> Any:
    answer = check(attempt)
    return asyncio.run(_within(answer, seconds)) if inspect.isawaitable(answer) else answer


async def _within(answer: Awaitable[Any], seconds: float) -> Any:
    return await asyncio.wait_for(answer, seconds)
