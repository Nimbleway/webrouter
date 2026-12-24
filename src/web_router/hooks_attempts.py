"""Policy hooks on each attempt: every backend a call would send to is checked before it is sent anything."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel

from web_router.constants_checks import CHECK_TIMED_OUT, CHECK_TIMEOUT_S, CHECKS_FULL
from web_router.exceptions_governance import GovernanceUnavailable
from web_router.hooks import PolicyCall, PolicyHook, abefore, no_decision, policy_call
from web_router.routing.attempt_hooks import attempt_hooks
from web_router.routing.isolated_check import isolated

if TYPE_CHECKING:
    from web_router.routing.attempts import Attempt

_POLICED: ContextVar[bool] = ContextVar("web_router_policed", default=False)


def policing() -> bool:
    """Whether the calls made here run inside a hook check, such as an MCP server's tool call: they then neither
    read nor write the response cache."""
    return _POLICED.get()


@contextmanager
def policed(
    hooks: Sequence[PolicyHook], method: str, request: BaseModel | dict[str, Any]
) -> Iterator[PolicyCall | None]:
    """:func:`checking_attempts` over a new call for ``request``, the call its response is checked under."""
    if not hooks:
        yield None
        return
    call = policy_call(method, request if isinstance(request, dict) else request.model_dump(exclude_unset=True))
    with checking_attempts(hooks, call):
        yield call


@contextmanager
def checking_attempts(hooks: Sequence[PolicyHook], call: PolicyCall | None) -> Iterator[None]:
    """Each attempt the block's calls make checked first, as ``call`` (:mod:`.routing.attempt_hooks`).

    Each backend a call would send to is checked as a call of its own, under ``call``'s id: its request as that
    backend would be sent it, with ``provider`` added. That runs before a router ranks it and again before it is
    sent, a fallback and each ``max`` member included, unless that same request was already allowed. A refusal
    stops the call, and the backend is never sent anything.
    """
    if call is None or not hooks:
        yield
        return
    token = _POLICED.set(True)
    try:
        with attempt_hooks(admit=_admit(hooks, call)):
            yield
    finally:
        _POLICED.reset(token)


def _admit(hooks: Sequence[PolicyHook], call: PolicyCall) -> Callable[[Attempt], bool]:
    allowed: set[tuple[str, str]] = set()
    asks = [(hook, isolated(_check(hook, call))) for hook in hooks]  # each hook on a thread and clock of its own

    def admit(attempt: Attempt) -> bool:
        seen = (attempt.id, repr(attempt.request))  # repr: a value JSON cannot hold is still compared
        if seen not in allowed:
            for hook, asked in asks:
                _asked(hook, asked, attempt)
            allowed.add(seen)
        return True

    return admit


def _check(hook: PolicyHook, call: PolicyCall) -> Callable[[Attempt], Awaitable[bool]]:
    async def check(attempt: Attempt) -> bool:
        data = {**attempt.request.model_dump(exclude_unset=True), "provider": attempt.provider}
        await abefore([hook], policy_call(attempt.tool, data, call.id))
        return True

    return check


def _asked(hook: PolicyHook, asked: Callable[[Attempt], object], attempt: Attempt) -> None:
    try:
        asked(attempt)
    except GovernanceUnavailable as exc:
        if type(exc) is not GovernanceUnavailable or CHECKS_FULL in str(exc):  # the hook's own error, or never run
            raise
        no_decision(hook, CHECK_TIMED_OUT.format(seconds=CHECK_TIMEOUT_S))  # ran, gave no answer in time
