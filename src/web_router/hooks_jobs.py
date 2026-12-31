"""Policy hooks on a job: its start or reattach checked as a call is, its answer before any poll shows it."""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Sequence
from concurrent.futures import Future
from typing import Any, TypeVar, overload

from web_router.constants_policy import JOB_CHECK_WAIT, LOG_POLICY_ANSWER_UNCHECKED, POLICY_CHECK_CANCELLED
from web_router.exceptions import BrowseTimeoutError, ResearchTimeoutError
from web_router.exceptions_policy import PolicyError, PolicyUnavailableError
from web_router.hooks import PolicyCall, PolicyHook, acheck_response, apart, policy_call
from web_router.hooks_attempts import check_attempt
from web_router.providers._deadline import no_deadline
from web_router.providers.base import BrowseJob, Job, ResearchJob
from web_router.routing.attempts import Attempt
from web_router.routing.contract import ToolName
from web_router.types import BrowseResponse, NormalizedRequest, ResearchResponse

_LOG = logging.getLogger(__name__)
_JobT = TypeVar("_JobT", bound="Job[Any, Any, Any]")
_Outcome = tuple[Any, BaseException | None]
"""A check's end: the answer as the hooks leave it, or what the check raised."""


class JobGate:
    """Holds a job's answer until the hooks have checked it (``Job.gate``).

    Polls that overlap on one event loop, or on threads, wait for one check. A thread and a loop, or two loops, each
    run their own, as waiting for each other's could block forever. The first check to pass or refuse the answer
    decides it for every poll. One that ends any other way, such as with no decision, is not kept: the next poll asks
    the hooks again about the same answer, without polling the backend.
    """

    def __init__(self, hooks: Sequence[PolicyHook], call: PolicyCall) -> None:
        self._hooks, self._call = hooks, call
        self._answered: Any = None  # the progress that brought the answer, unchecked: never shown
        self._decided: _Outcome | None = None  # kept for every poll: the answer that passed, or the refusal
        self._check: Future[_Outcome] | None = None  # the sync polls' last check
        self._tasks: dict[asyncio.AbstractEventLoop, asyncio.Task[_Outcome]] = {}  # the async polls', until done
        self._lock = threading.Lock()

    @property
    def holding(self) -> bool:
        """Whether the run brought an answer, which no job shows before it has passed."""
        return self._answered is not None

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
        with self._lock:
            if self._decided is not None:
                return self._shown(self._decided)
            if self._check is None or self._check.done():
                self._forget(None)
                self._check = apart(self._outcome())
            check = self._check
        return self._shown(check.result())

    async def apassed(self, progress: Any) -> Any:
        """:meth:`passed`, awaited: the check runs on this poll's loop, where a hook may use the async router it is
        set on. A poll cancelled while it waits leaves the check running for the others."""
        if self._answered is None or progress.response is not None:
            return progress
        if self._decided is not None:
            return self._shown(self._decided)
        loop = asyncio.get_running_loop()
        task = self._tasks.get(loop)
        if task is None or task.done():
            task = self._tasks[loop] = loop.create_task(self._outcome())
            task.add_done_callback(self._forget)
        return self._shown(await asyncio.shield(task))

    def _forget(self, finished: asyncio.Task[_Outcome] | None) -> None:
        """Let go of ``finished``, and of each check whose loop closed under it, which would keep that loop alive."""
        for loop, task in self._tasks.copy().items():  # another loop's poll may add its own meanwhile
            if task is finished or loop.is_closed():
                self._tasks.pop(loop, None)

    async def _outcome(self) -> _Outcome:
        """One check's end, or the decision another reached first. It never raises, so each poll can be handed it."""
        try:
            with no_deadline():  # the first poll's own, which must not cut short the check every other one waits for
                outcome: _Outcome = await acheck_response(self._hooks, self._call, self._answered.response), None
        except PolicyError as error:
            outcome = None, error
        except asyncio.CancelledError:  # the hook's own, or its loop's end; raised, it would read as the poll's
            return self._decided or (None, PolicyUnavailableError(POLICY_CHECK_CANCELLED))
        except BaseException as error:
            return self._decided or (None, error)
        with self._lock:
            self._decided = self._decided or outcome
            return self._decided

    def _shown(self, outcome: _Outcome) -> Any:
        response, error = outcome
        if error is None:
            return self._answered.model_copy(update={"response": response, "detail": None})
        if isinstance(error, PolicyError):
            raise error.with_traceback(None)  # one error for every poll: else each would add its frames to the last's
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


@overload
async def answered(job: ResearchJob, wait: float) -> ResearchResponse | None: ...
@overload
async def answered(job: BrowseJob, wait: float) -> BrowseResponse | None: ...


async def answered(job: ResearchJob | BrowseJob, wait: float) -> ResearchResponse | BrowseResponse | None:
    """``job``'s answer, or ``None`` when its handle is what there is to show.

    That is one still going after ``wait`` seconds, and one that finished with an answer the router's own policy
    hooks could not decide on, or are still checking ``JOB_CHECK_WAIT`` seconds after that wait: it is billed, so an
    error in place of its handle would have the model pay for another. The check goes on, and the next poll on this
    event loop joins it.
    """
    limit = None if job.gate is None else wait + JOB_CHECK_WAIT
    try:
        return await asyncio.wait_for(job.aresult(timeout=wait), limit)
    except PolicyError:
        raise
    except Exception as error:
        if job.awaits_check:  # a timeout too: the run is over, so it is the check's
            _LOG.warning(LOG_POLICY_ANSWER_UNCHECKED, type(error).__name__)  # not its text: it may quote the answer
        elif not isinstance(error, (ResearchTimeoutError, BrowseTimeoutError, TimeoutError)):
            raise
        return None
