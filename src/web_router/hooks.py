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
from collections.abc import Collection, Coroutine, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Protocol, TypeVar
from uuid import uuid4

from pydantic import BaseModel

from web_router._urls import urls_in
from web_router.constants_policy import LOG_POLICY_FAIL_OPEN, POLICY_EVERY_PAGE_REMOVED
from web_router.exceptions_policy import PolicyError, PolicyUnavailableError
from web_router.types import ExtractResponse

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


def policy_call(method: str, data: dict[str, Any]) -> PolicyCall:
    """A new :class:`PolicyCall` for ``data``, with the URLs found in its strings as written."""
    text = "\n".join(_strings(data))
    return PolicyCall(uuid4().hex, method, data, tuple(dict.fromkeys(urls_in(text))))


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
    hooks: Sequence[PolicyHook], method: str, request: BaseModel | dict[str, Any]
) -> PolicyCall | None:
    """The hooks' check of a library call's request: the call its response is checked under, ``None`` with none."""
    if not hooks:
        return None
    call = policy_call(method, request if isinstance(request, dict) else request.model_dump(exclude_unset=True))
    await abefore(hooks, call)
    return call


def check_request(hooks: Sequence[PolicyHook], method: str, request: BaseModel | dict[str, Any]) -> PolicyCall | None:
    """:func:`acheck_request` from sync code."""
    return _run(acheck_request(hooks, method, request)) if hooks else None


async def acheck_prompt(hooks: Sequence[PolicyHook], methods: Collection[str], prompt: str) -> None:
    """The hooks' check of a ``plan()`` prompt, as a call of each method it may run."""
    checks = [asyncio.ensure_future(abefore(hooks, policy_call(method, {"prompt": prompt}))) for method in methods]
    try:
        await asyncio.gather(*checks)
    finally:
        for check in checks:
            check.cancel()  # a refusal in one stops the others


def check_prompt(hooks: Sequence[PolicyHook], methods: Collection[str], prompt: str) -> None:
    """:func:`acheck_prompt` from sync code."""
    if hooks:
        _run(acheck_prompt(hooks, methods, prompt))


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


def check_response(hooks: Sequence[PolicyHook], call: PolicyCall | None, response: _ModelT) -> _ModelT:
    """:func:`acheck_response` from sync code."""
    return response if call is None else _run(acheck_response(hooks, call, response))


def _run(check: Coroutine[Any, Any, _T]) -> _T:
    """``check`` on a thread and a loop of its own, so it ends in a forked process and inside a running loop too."""
    with ThreadPoolExecutor(1) as pool:
        return pool.submit(asyncio.run, check).result()


__all__ = ["PolicyCall", "PolicyHook", "no_decision", "policy_call"]
