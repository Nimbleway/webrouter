"""What an ``admit`` hook (:mod:`.attempt_hooks`) may answer, and how each answer is read."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from web_router.constants_errors import MSG_GOVERNANCE_DENIED
from web_router.exceptions_governance import GovernanceError, GovernanceViolation
from web_router.routing.check_pool import Check, ask, unavailable

if TYPE_CHECKING:
    from web_router.routing.attempts import Attempt


@dataclass(frozen=True)
class Deny:
    """What ``admit`` returns to stop the call, with why: the call raises :class:`~web_router.GovernanceViolation`."""

    reason: str


def undenied(check: Check, attempt: Attempt) -> Any:
    """``check``'s answer on ``attempt``, run apart from the call (:mod:`.check_pool`); raises for a :class:`Deny`,
    and for a check that raised, ran out of time or could not run."""
    try:
        answer = ask(check, attempt)
    except GovernanceError:
        raise
    except Exception as exc:
        raise unavailable(attempt, type(exc).__name__) from exc
    if isinstance(answer, Deny):
        raise GovernanceViolation(MSG_GOVERNANCE_DENIED.format(attempt=attempt.id, reason=answer.reason))
    return answer


def decided(admit: Check, attempt: Attempt) -> bool:
    """``admit``'s answer on ``attempt``; raises as :func:`undenied` does, and for anything else not a ``bool``."""
    answer = undenied(admit, attempt)
    if type(answer) is not bool:
        raise unavailable(attempt, type(answer).__name__)
    return answer
