"""Policy hooks on a job: its start or reattach checked as a call is, and its answer checked once, whoever polls."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Sequence
from concurrent.futures import Future, wait
from typing import Any, TypeVar

from web_router.exceptions_policy import PolicyError
from web_router.hooks import PolicyCall, PolicyHook, acheck_response, apart, policy_call
from web_router.hooks_attempts import check_attempt
from web_router.providers._deadline import no_deadline
from web_router.providers.base import Job
from web_router.routing.attempts import Attempt
from web_router.routing.contract import ToolName
from web_router.types import NormalizedRequest

_JobT = TypeVar("_JobT", bound="Job[Any, Any, Any]")
_Outcome = tuple[Any, BaseException | None]
"""A check's end: the answer as the hooks leave it, or what the check raised."""


class JobGate:
    """Holds a job's answer until the hooks have checked it (``Job.gate``).

    The first poll to see the answer starts the check, and every other poll waits for that one. Each then gets the
    answer as the hooks leave it, or the same refusal. A check that ends any other way, such as with no decision, is
    not kept: the next poll asks the hooks again about the same answer, without polling the backend.
    """

    def __init__(self, hooks: Sequence[PolicyHook], call: PolicyCall) -> None:
        self._hooks, self._call = hooks, call
        self._answered: Any = None  # the progress that brought the answer, unchecked: never shown
        self._check: Future[_Outcome] | None = None
        self._lock = threading.Lock()

    def held(self, progress: Any) -> Any:
        """``progress`` as the job may show it: an unchecked answer left out, and what a backend notes as it runs."""
        if progress.response is not None and self._answered is None:  # the first is the one that was metered
            self._answered = progress
        if self._answered is not None:  # a slow poll that saw the run going still does not bring it back
            return self._answered.model_copy(update={"response": None, "detail": None})
        # A failed run's ``detail`` says why, unchecked, as its error does; a running one's is only a note.
        return progress if progress.is_terminal else progress.model_copy(update={"detail": None})

    def passed(self, progress: Any) -> Any:
        """``progress`` with the answer the hooks passed, waiting for their check; as it is with no answer to check.

        Raises:
            PolicyError: when a hook refused the answer, now or on an earlier poll.
        """
        if self._answered is None or progress.response is not None:
            return progress
        check = self._checking()
        wait([check])
        return self._shown(check)

    async def apassed(self, progress: Any) -> Any:
        """:meth:`passed`, awaited. A poll cancelled while it waits leaves the check running for the others."""
        if self._answered is None or progress.response is not None:
            return progress
        check = self._checking()
        await asyncio.wrap_future(check)
        return self._shown(check)

    def _checking(self) -> Future[_Outcome]:
        """The one check of the answer, started here unless another poll did."""
        with self._lock:
            if self._check is None:
                self._check = apart(self._outcome())
            return self._check

    async def _outcome(self) -> _Outcome:
        try:
            with no_deadline():  # the first poll's own, which must not cut short the check every other one waits for
                return await acheck_response(self._hooks, self._call, self._answered.response), None
        except BaseException as error:  # handed to every poll that waits, rather than raised in the check's own thread
            return None, error

    def _shown(self, check: Future[_Outcome]) -> Any:
        response, error = check.result()
        if error is None:
            return self._answered.model_copy(update={"response": response, "detail": None})
        if isinstance(error, PolicyError):
            raise error.with_traceback(None)  # one error for every poll: else each would add its frames to the last's
        with self._lock:
            if self._check is check:
                self._check = None
        raise error


def gated(job: _JobT, hooks: Sequence[PolicyHook], call: PolicyCall | None) -> _JobT:
    """``job``, showing no answer until ``hooks`` have checked it as ``call``'s; as it is with no hooks."""
    if call is not None:
        job.hold(JobGate(hooks, call))
    return job


def reattach_call(
    hooks: Sequence[PolicyHook], tool: ToolName, provider: str, request: NormalizedRequest
) -> PolicyCall | None:
    """The hooks' check of a reattach, before ``provider`` is asked anything: the call the job's answer is checked
    under, ``None`` with no hooks."""
    if not hooks:
        return None
    call = policy_call(tool, request.model_dump(exclude_unset=True))
    check_attempt(hooks, call, Attempt(tool=tool, provider=provider, request=request))
    return call
