"""Policy hooks on each attempt: every backend a call would send to is checked before it is sent anything."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from functools import partial
from time import monotonic
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel

from web_router.constants_checks import CHECK_TIMED_OUT, CHECK_TIMEOUT_S
from web_router.exceptions_policy import PolicyUnavailableError
from web_router.hooks import PolicyCall, PolicyHook, abefore, no_decision, policy_call
from web_router.providers._deadline import call_budget
from web_router.routing.admit_answer import CheckTimedOutError, decided
from web_router.routing.attempt_hooks import attempt_hooks
from web_router.routing.isolated_check import isolated, within

if TYPE_CHECKING:
    from web_router.routing.attempts import Attempt
    from web_router.routing.contract import Candidate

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


def check_attempt(hooks: Sequence[PolicyHook], call: PolicyCall, attempt: Attempt) -> None:
    """``attempt`` checked as :func:`checking_attempts` checks one a call makes, for a request no call scope sends."""
    decided(_admit(hooks, call), attempt)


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
    except CheckTimedOutError:  # ran, gave no answer in time; any other error, or a check never run, refuses
        no_decision(hook, CHECK_TIMED_OUT.format(seconds=CHECK_TIMEOUT_S))


def check_prompt(
    hooks: Sequence[PolicyHook], call: PolicyCall | None, offered: Iterable[Candidate], prompt: str
) -> None:
    """A ``plan()`` prompt checked, under ``call``'s id, as a call of each method ``offered``.

    Each hook's check runs as :mod:`.routing.isolated_check` runs an attempt's, with :data:`.CHECK_TIMEOUT_S` to
    answer, or less when the call's deadline leaves less; a hook that blocks its thread holds the call no longer.
    """
    if call is None:
        return
    for method in sorted({candidate.tool for candidate in offered}):
        asked = policy_call(method, {"prompt": prompt}, call.id)
        for hook in hooks:
            wait = call_budget(CHECK_TIMEOUT_S)
            answer = within(partial(abefore, [hook]), asked, monotonic() + wait, PolicyUnavailableError)
            if answer is None:
                no_decision(hook, CHECK_TIMED_OUT.format(seconds=wait))  # the time it was given, not always 2 s
            else:
                answer.result()  # a refusal, or the hook's own error


async def acheck_prompt(
    hooks: Sequence[PolicyHook], call: PolicyCall | None, offered: Iterable[Candidate], prompt: str
) -> None:
    """:func:`check_prompt` without blocking the event loop."""
    if call is not None:
        await asyncio.to_thread(check_prompt, hooks, call, offered, prompt)  # in a copy of the call's context
