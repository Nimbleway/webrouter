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
are awaited -- except a submitted job's ``after_call``, which runs inside a
poll. On :class:`~web_router.WebRouter` a hook that returns an awaitable is a
:class:`~web_router.ConfigurationError`.
"""

from __future__ import annotations

import inspect
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol, TypeVar

from pydantic import BaseModel

from web_router.exceptions import ConfigurationError, WebRouterError
from web_router.routing.contract import ToolName
from web_router.types import BrowseRequest, ExtractRequest, NormalizedRequest

_ResponseT = TypeVar("_ResponseT", bound=BaseModel)

MSG_ASYNC_JOB_HOOK = (
    "{hook}.after_call is a coroutine; a submitted {tool} job's answer is seen inside a poll, so its after_call "
    "must be a plain function."
)
MSG_SYNC_ASYNC_HOOK = "{hook}.{method} returned an awaitable; use AsyncWebRouter for coroutine hooks."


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


def sync_after_call(hooks: Sequence[object], tool: str) -> None:
    """Refuse, before a job starts, a coroutine ``after_call``: a job's answer is seen inside a poll, never awaited.

    Raises:
        ConfigurationError: naming the hook, so it is fixed before anything is billed.
    """
    for hook in hooks:
        if inspect.iscoroutinefunction(getattr(hook, "after_call", None)):
            raise ConfigurationError(MSG_ASYNC_JOB_HOOK.format(hook=_name(hook), tool=tool))
