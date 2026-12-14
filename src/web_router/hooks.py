"""Call hooks: caller code that sees a call before a backend is sent anything, and its response after.

Experimental. A hook is any object with a ``before_call`` method, an
``after_call`` method, or both; pass a list as ``WebRouter(hooks=[...])``.
They run, in list order, on search, extract, answer, research and browse
called directly, on ``run()``, and on ``submit_research`` / ``submit_browse``
(``docs/hooks.mdx`` lists what they do not see):

- ``before_call(call)`` runs once the request is ready to send -- after a
  router or budget set its options -- and before any backend is called. It
  refuses the call by raising :class:`HookRefusedError`; anything it returns
  is ignored.
- ``after_call(call, response)`` runs on the response, after it is written to
  the spend log. It returns the response to hand on -- the same one, or a copy
  with results removed -- or ``None`` to keep it, and refuses by raising
  :class:`HookRefusedError`.

A hook sees :class:`HookedCall`: the method, the query and the URLs, never the
request model itself. The router does not judge what a hook decides; a hook
that raises anything else fails the call with that error.

On :class:`~web_router.AsyncWebRouter` a hook's methods may be coroutines, and
are awaited, a submitted job's ``after_call`` included: ``astatus()`` and
``aresult()`` await it (:class:`JobGate`). On :class:`~web_router.WebRouter`,
and on a job's ``status()`` and ``result()``, a hook that returns an awaitable
is a :class:`~web_router.ConfigurationError`.
"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Protocol, TypeVar, cast

from pydantic import BaseModel

from web_router.exceptions import ConfigurationError, WebRouterError
from web_router.routing.contract import ToolName
from web_router.types import BrowseRequest, ExtractRequest, NormalizedRequest

_ResponseT = TypeVar("_ResponseT", bound=BaseModel)

MSG_SYNC_ASYNC_HOOK = (
    "{hook}.{method} returned an awaitable; coroutine hooks need AsyncWebRouter, and a job's answer needs "
    "astatus() or aresult()."
)


class HookRefusedError(WebRouterError):
    """A call hook refused the call or its response; ``reason`` says why, in the hook's words."""

    def __init__(self, reason: str, *, hook: str | None = None) -> None:
        self.reason = reason
        self.hook = hook
        super().__init__(f"refused by {hook}: {reason}" if hook else f"refused: {reason}")


@dataclass(frozen=True)
class HookedCall:
    """The call a hook is shown, read from the request that is sent: after a router or budget set its options."""

    tool: ToolName
    """The method: ``search``, ``extract``, ``answer``, ``research`` or ``browse``."""
    query: str | None
    """The text the call sends a backend: a search, answer or research query, or a browse task."""
    urls: tuple[str, ...]
    """The URLs the call will fetch or open: an extract's ``urls``, a browse's ``start_url``."""


def hooked_call(tool: ToolName, request: NormalizedRequest) -> HookedCall:
    """What hooks are shown of ``request``, about to be sent for ``tool``."""
    urls: tuple[str, ...] = ()
    if isinstance(request, ExtractRequest):
        urls = tuple(request.urls)
    elif isinstance(request, BrowseRequest) and request.start_url:
        urls = (request.start_url,)
    text = getattr(request, "query", None) or getattr(request, "task", None)
    return HookedCall(tool, text if isinstance(text, str) else None, urls)


class CallHook(Protocol):
    """Either method may be left out."""

    def before_call(self, call: HookedCall) -> Any: ...

    def after_call(self, call: HookedCall, response: Any) -> Any: ...


def _name(hook: object) -> str:
    return getattr(hook, "name", None) or type(hook).__name__


def _sync(hook: object, method: str, result: Any) -> Any:
    if inspect.isawaitable(result):
        if inspect.iscoroutine(result):
            result.close()
        raise ConfigurationError(MSG_SYNC_ASYNC_HOOK.format(hook=_name(hook), method=method))
    return result


def _named(hook: object, error: HookRefusedError) -> HookRefusedError:
    if error.hook is None:
        error.hook = _name(hook)
        error.args = (f"refused by {error.hook}: {error.reason}",)
    return error


def run_before(hooks: Sequence[object], call: HookedCall) -> None:
    """Run every hook's ``before_call``; the first refusal stops the call."""
    for hook in hooks:
        before = getattr(hook, "before_call", None)
        if before is None:
            continue
        try:
            _sync(hook, "before_call", before(call))
        except HookRefusedError as error:
            raise _named(hook, error) from None


def run_after(hooks: Sequence[object], call: HookedCall, response: _ResponseT) -> _ResponseT:
    """Thread ``response`` through every hook's ``after_call``, in order."""
    for hook in hooks:
        after = getattr(hook, "after_call", None)
        if after is None:
            continue
        try:
            replaced = _sync(hook, "after_call", after(call, response))
        except HookRefusedError as error:
            raise _named(hook, error) from None
        response = _kept(hook, response, replaced)
    return response


async def arun_before(hooks: Sequence[object], call: HookedCall) -> None:
    """:func:`run_before`, awaiting a coroutine hook."""
    for hook in hooks:
        before = getattr(hook, "before_call", None)
        if before is None:
            continue
        try:
            result = before(call)
            if inspect.isawaitable(result):
                await result
        except HookRefusedError as error:
            raise _named(hook, error) from None


async def arun_after(hooks: Sequence[object], call: HookedCall, response: _ResponseT) -> _ResponseT:
    """:func:`run_after`, awaiting a coroutine hook."""
    for hook in hooks:
        after = getattr(hook, "after_call", None)
        if after is None:
            continue
        try:
            replaced = after(call, response)
            if inspect.isawaitable(replaced):
                replaced = await replaced
        except HookRefusedError as error:
            raise _named(hook, error) from None
        response = _kept(hook, response, replaced)
    return response


def _kept(hook: object, response: _ResponseT, replaced: Any) -> _ResponseT:
    """``replaced`` when a hook handed back a response of the same type; ``response`` for ``None``."""
    if replaced is None:
        return response
    if not isinstance(replaced, type(response)):
        raise ConfigurationError(
            f"{_name(hook)}.after_call returned {type(replaced).__name__}; return a {type(response).__name__} or None."
        )
    return replaced


class _Finished(Protocol):
    @property
    def response(self) -> Any: ...

    def model_copy(self, *, update: dict[str, Any]) -> Any: ...


_ProgressT = TypeVar("_ProgressT", bound=_Finished)


class JobGate:
    """A submitted job's answer shown to its router's ``after_call`` hooks once, before the job hands it to anyone.

    The job passes each progress it polls through here (``Job.gate``). The first that carries the answer runs the
    hooks; the answer they hand on is what every poll waiting on them gets, and the gate then takes itself off the
    job, as its ``stamp`` does. A refusal is kept instead: every later poll raises it again without running the hooks
    a second time, and the job never stores the refused answer. ``astatus()`` and ``aresult()`` await a coroutine
    hook, and concurrent polls wait for the one running the hooks.
    """

    def __init__(self, job: Any, hooks: Sequence[object], call: HookedCall) -> None:
        self._job, self._hooks, self._call = job, hooks, call
        self._handed: Any = None
        self._refusal: HookRefusedError | None = None
        self._lock = asyncio.Lock()

    def passed(self, progress: _ProgressT) -> _ProgressT:
        """``progress`` with its answer as the hooks hand it on; as it is while the run has no answer.

        Raises:
            HookRefusedError: when a hook refused the answer, now or on an earlier poll.
            ConfigurationError: for a coroutine hook, which only ``astatus()`` / ``aresult()`` can await.
        """
        if self._settled(progress):
            return cast(_ProgressT, self._handed or progress)
        with self._deciding():
            return self._handed_on(progress, run_after(self._hooks, self._call, progress.response))

    async def apassed(self, progress: _ProgressT) -> _ProgressT:
        """:meth:`passed`, awaiting a coroutine hook."""
        async with self._lock:
            if self._settled(progress):
                return cast(_ProgressT, self._handed or progress)
            with self._deciding():
                return self._handed_on(progress, await arun_after(self._hooks, self._call, progress.response))

    def _settled(self, progress: _Finished) -> bool:
        """Whether there is nothing to run: no answer yet, or the hooks already passed one; raise their refusal."""
        if self._refusal is not None:
            raise self._refusal
        return self._handed is not None or progress.response is None

    @contextmanager
    def _deciding(self) -> Iterator[None]:
        try:
            yield
        except HookRefusedError as refusal:
            self._refusal = refusal
            raise

    def _handed_on(self, progress: _ProgressT, response: Any) -> _ProgressT:
        self._handed = progress.model_copy(update={"response": response})
        self._job.gate = None  # passed once: the job keeps what the hooks handed on, as it does its stamped answer
        return cast(_ProgressT, self._handed)


def gate_job(job: Any, hooks: Sequence[object], tool: ToolName, request: NormalizedRequest) -> None:
    """Hold ``job``'s answer to ``hooks``' ``after_call`` (:class:`JobGate`); nothing when none of them has one."""
    if any(getattr(hook, "after_call", None) for hook in hooks):
        job.gate = JobGate(job, hooks, hooked_call(tool, request))
