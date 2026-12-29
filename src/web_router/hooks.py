"""Policy hooks: a service that sees each call before it runs, and its response before it is returned.

Pass hooks in code, ``WebRouter(hooks=[...])``, or configure them on the MCP server; with none, nothing runs.
Hooks run in the order given, and either step refuses by raising
:class:`~web_router.exceptions_policy.PolicyError`. A hook whose service gives no decision raises
:class:`~web_router.exceptions_policy.PolicyUnavailableError`: the call is refused, unless the hook's ``fail_open``
is true, when it goes through with a warning.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextvars import Context, copy_context
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol, TypeVar
from uuid import uuid4

from pydantic import BaseModel

from web_router._urls import urls_in
from web_router.constants_checks import CHECK_TIMED_OUT, CHECK_TIMEOUT_S
from web_router.constants_policy import LOG_POLICY_FAIL_OPEN, POLICY_EVERY_PAGE_REMOVED
from web_router.exceptions_policy import PolicyError, PolicyUnavailableError
from web_router.providers._deadline import call_budget
from web_router.types import ExtractResponse

if TYPE_CHECKING:
    from web_router.routing.contract import Candidate

_ModelT = TypeVar("_ModelT", bound=BaseModel)
_T = TypeVar("_T")
_LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class PolicyCall:
    """One call as a hook sees it: the same object before the call and after it."""

    id: str
    method: str
    """The library method, such as ``search`` or ``extract``, or the MCP tool's name."""
    data: dict[str, Any]
    """The request as JSON data, or ``{"tool": ..., "arguments": ...}`` for an MCP tool call."""
    urls: tuple[str, ...]
    """Every URL written anywhere in ``data``."""


class PolicyHook(Protocol):
    @property
    def fail_open(self) -> bool:
        """Whether a call the service gave no decision on goes through, with a warning, instead of being refused."""

    async def before_call(self, call: PolicyCall) -> None:
        """Raise :class:`~web_router.exceptions_policy.PolicyError` to refuse ``call`` before anything is sent."""

    async def after_call(self, call: PolicyCall, response: dict[str, Any]) -> dict[str, Any] | None:
        """``response`` without what the policy removes, ``None`` to keep it whole; raise to refuse all of it."""


def policy_call(method: str, data: dict[str, Any], call_id: str | None = None) -> PolicyCall:
    """A :class:`PolicyCall` for ``data``, with the URLs found in its strings as written; a new id unless given."""
    text = "\n".join(_strings(data))
    return PolicyCall(call_id or uuid4().hex, method, data, tuple(dict.fromkeys(urls_in(text))))


def _strings(value: Any) -> Iterator[str]:
    """Every string in ``value``, keys and items included; anything else as ``str`` gives it."""
    if isinstance(value, Mapping | list | tuple | set):
        for item in value.items() if isinstance(value, Mapping) else value:
            yield from _strings(item)
    else:
        yield str(value)


def no_decision(hook: PolicyHook, reason: str) -> None:
    """Refuse a call ``hook``'s service gave no decision on; with its ``fail_open``, log a warning and go on.

    Raises:
        PolicyUnavailableError: unless ``hook.fail_open``.
    """
    if not hook.fail_open:
        raise PolicyUnavailableError(reason)
    _LOG.warning(LOG_POLICY_FAIL_OPEN, reason)


async def abefore(hooks: Sequence[PolicyHook], call: PolicyCall) -> None:
    """Each hook's :meth:`PolicyHook.before_call`, in order."""
    for hook in hooks:
        try:
            await hook.before_call(call)
        except PolicyUnavailableError as exc:
            no_decision(hook, exc.reason)


async def aafter(hooks: Sequence[PolicyHook], call: PolicyCall, response: dict[str, Any]) -> dict[str, Any] | None:
    """``response`` as the hooks leave it, each reading what the one before kept; ``None`` when none removed a thing."""
    kept = None
    for hook in hooks:
        try:
            changed = await hook.after_call(call, response if kept is None else kept)
        except PolicyUnavailableError as exc:
            no_decision(hook, exc.reason)
            changed = None
        kept = kept if changed is None else changed
    return kept


async def acheck_request(
    hooks: Sequence[PolicyHook], method: str, request: dict[str, Any], call_id: str | None = None
) -> PolicyCall | None:
    """The hooks' check of a call's request: the call its response is checked under, ``None`` with none."""
    if not hooks:
        return None
    call = policy_call(method, request, call_id)
    await abefore(hooks, call)
    return call


async def acheck_response(hooks: Sequence[PolicyHook], call: PolicyCall | None, response: _ModelT) -> _ModelT:
    """``response`` as the hooks leave it; without ``raw`` when they removed anything, which ``raw`` may repeat.

    Raises:
        PolicyError: when a hook refuses the response, or removes every page of an extract.
    """
    if call is None:
        return response
    data = await aafter(hooks, call, response.model_dump(exclude={"raw"}))
    if data is None:
        return response
    if isinstance(response, ExtractResponse) and response.documents and not data.get("documents"):
        raise PolicyError(POLICY_EVERY_PAGE_REMOVED)
    return type(response).model_validate({**data, "raw": None})


async def acheck_prompt(
    hooks: Sequence[PolicyHook], call: PolicyCall | None, offered: Iterable[Candidate], prompt: str
) -> None:
    """A ``plan()`` prompt checked, under ``call``'s id, as a call of each method ``offered``, each hook's check
    with :data:`.CHECK_TIMEOUT_S` to answer, or less when the call's deadline leaves less."""
    if call is None:
        return
    for method in sorted({candidate.tool for candidate in offered}):
        asked = policy_call(method, {"prompt": prompt}, call.id)
        for hook in hooks:
            wait = call_budget(CHECK_TIMEOUT_S)
            try:
                await asyncio.wait_for(abefore([hook], asked), wait)
            except TimeoutError:
                no_decision(hook, CHECK_TIMED_OUT.format(seconds=wait))  # the time it was given, not always 2 s


def check_prompt(
    hooks: Sequence[PolicyHook], call: PolicyCall | None, offered: Iterable[Candidate], prompt: str
) -> None:
    """:func:`acheck_prompt` from sync code."""
    if call is not None:
        _run(acheck_prompt(hooks, call, offered, prompt), copy_context())  # the call's deadline, as async sees it


def check_response(hooks: Sequence[PolicyHook], call: PolicyCall | None, response: _ModelT) -> _ModelT:
    """:func:`acheck_response` from sync code."""
    return response if call is None else _run(acheck_response(hooks, call, response))


def _run(check: Coroutine[Any, Any, _T], context: Context | None = None) -> _T:
    """``check`` on a thread and a loop of its own, so it ends in a forked process and inside a running loop too;
    in ``context`` when given."""
    with ThreadPoolExecutor(1) as pool:
        return pool.submit((context or Context()).run, asyncio.run, check).result()


__all__ = ["PolicyCall", "PolicyHook", "no_decision", "policy_call"]
