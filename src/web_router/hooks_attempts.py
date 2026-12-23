"""Policy hooks on each attempt: every backend a call would send to is checked before it is sent anything."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel

from web_router.exceptions_governance import GovernanceUnavailable
from web_router.hooks import PolicyCall, PolicyHook, abefore, no_decision, policy_call
from web_router.routing.attempt_hooks import attempt_hooks
from web_router.routing.isolated_check import isolated

if TYPE_CHECKING:
    from web_router.routing.attempts import Attempt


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
    with attempt_hooks(admit=_admit(hooks, call)):
        yield


def _admit(hooks: Sequence[PolicyHook], call: PolicyCall) -> Callable[[Attempt], bool]:
    allowed: set[tuple[str, str]] = set()

    async def check(attempt: Attempt) -> bool:
        data = {**attempt.request.model_dump(exclude_unset=True), "provider": attempt.provider}
        await abefore(hooks, replace(policy_call(attempt.tool, data), id=call.id))
        return True

    asked = isolated(check)  # on a thread of its own: a hook's service is slow or async

    def admit(attempt: Attempt) -> bool:
        seen = (attempt.id, repr(attempt.request))  # repr: a value JSON cannot hold is still compared
        if seen not in allowed:
            try:
                asked(attempt)
            except GovernanceUnavailable as exc:
                if type(exc) is not GovernanceUnavailable:  # a hook's own error, raised as it raised it
                    raise
                for hook in hooks:  # no answer in time, or too many checks running: no decision
                    no_decision(hook, str(exc))
            allowed.add(seen)
        return True

    return admit
