"""What an ``admit`` hook (:mod:`.attempt_hooks`) may answer, and how each answer is read."""

from __future__ import annotations

import inspect
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from web_router.constants_errors import MSG_GOVERNANCE_DENIED, MSG_GOVERNANCE_UNAVAILABLE
from web_router.exceptions import DeadlineExceededError
from web_router.exceptions_governance import GovernanceError, GovernanceUnavailable, GovernanceViolation
from web_router.providers._deadline import Deadline, current_deadline

if TYPE_CHECKING:
    from web_router.routing.attempts import Attempt


@dataclass(frozen=True)
class Deny:
    """What ``admit`` returns to stop the call, with why: the call raises :class:`~web_router.GovernanceViolation`."""

    reason: str


class CallEndedError(DeadlineExceededError):
    """The call's own ``deadline`` ran out during an isolated check, so no backend is asked."""

    def __init__(self, provider: str, deadline: Deadline, detail: str) -> None:
        super().__init__(provider, deadline.seconds, tried=detail)
        self.deadline = deadline


class CheckTimedOutError(GovernanceUnavailable):
    """Raised by an isolated check whose hook gave no answer in time: the one :class:`GovernanceUnavailable` a hook
    that fails open may let through."""


def decided(admit: Callable[[Attempt], object], attempt: Attempt) -> bool:
    """``admit``'s answer on ``attempt``; raises for a :class:`Deny`, an awaitable, and anything else not a ``bool``."""
    try:
        answer = admit(attempt)
    except GovernanceError:
        raise
    except Exception as exc:
        if isinstance(exc, CallEndedError) and exc.deadline is current_deadline():  # not one of a call the hook made
            raise
        raise unavailable(attempt, type(exc).__name__) from exc
    if inspect.isawaitable(answer):
        getattr(answer, "close", lambda: None)()
        raise TypeError("admit must be a plain function: it is called synchronously, so an async one can never refuse")
    if isinstance(answer, Deny):
        raise GovernanceViolation(MSG_GOVERNANCE_DENIED.format(attempt=attempt.id, reason=answer.reason))
    if type(answer) is not bool:
        raise unavailable(attempt, type(answer).__name__)
    return answer


def unavailable(
    attempt: Attempt, detail: str, kind: type[GovernanceUnavailable] = GovernanceUnavailable
) -> GovernanceUnavailable:
    """The error for a hook that gave no valid decision on ``attempt``, saying why in ``detail``."""
    return kind(MSG_GOVERNANCE_UNAVAILABLE.format(attempt=attempt.id, detail=detail))
