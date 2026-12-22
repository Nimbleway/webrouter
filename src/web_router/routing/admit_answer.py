"""What an ``admit`` hook (:mod:`.attempt_hooks`) may answer, and how each answer is read."""

from __future__ import annotations

import inspect
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from web_router.constants_errors import MSG_GOVERNANCE_DENIED, MSG_GOVERNANCE_UNAVAILABLE
from web_router.exceptions_governance import GovernanceError, GovernanceUnavailable, GovernanceViolation

if TYPE_CHECKING:
    from web_router.routing.attempts import Attempt


@dataclass(frozen=True)
class Deny:
    """What ``admit`` returns to stop the call, with why: the call raises :class:`~web_router.GovernanceViolation`."""

    reason: str


def decided(admit: Callable[[Attempt], object], attempt: Attempt) -> bool:
    """``admit``'s answer on ``attempt``; raises for a :class:`Deny`, an awaitable, and anything else not a ``bool``."""
    try:
        answer = admit(attempt)
    except GovernanceError:
        raise
    except Exception as exc:
        raise unavailable(attempt, type(exc).__name__) from exc
    if inspect.isawaitable(answer):
        getattr(answer, "close", lambda: None)()
        raise TypeError("admit must be a plain function: it is called synchronously, so an async one can never refuse")
    if isinstance(answer, Deny):
        raise GovernanceViolation(MSG_GOVERNANCE_DENIED.format(attempt=attempt.id, reason=answer.reason))
    if type(answer) is not bool:
        raise unavailable(attempt, type(answer).__name__)
    return answer


def unavailable(attempt: Attempt, detail: str) -> GovernanceUnavailable:
    """The error for a hook that gave no valid decision on ``attempt``, saying why in ``detail``."""
    return GovernanceUnavailable(MSG_GOVERNANCE_UNAVAILABLE.format(attempt=attempt.id, detail=detail))
