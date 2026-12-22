"""Several checks on one attempt, composed so that none can undo another's decision.

Experimental, and not yet reached by a call. Each check answers
:class:`Allow`, :class:`~.admit_answer.Deny` or :class:`Rewrite`, and runs
apart from the call (:mod:`.check_pool`). They are asked twice. The first pass
goes from the innermost check to the outermost, each seeing the request as the
ones before it left it. The second asks every check again about the request
that will be sent, and takes no more rewrites. So text an inner check puts
back is still seen, and still denied, by the outer check that forbids it.
"""

from __future__ import annotations

from collections.abc import Sequence
from copy import deepcopy
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from web_router.constants_checks import CHECK_NOT_SETTLED, CHECK_REWROTE_KIND
from web_router.routing.admit_answer import undenied
from web_router.routing.check_pool import Check, unavailable
from web_router.types import NormalizedRequest

if TYPE_CHECKING:
    from web_router.routing.attempts import Attempt


@dataclass(frozen=True)
class Allow:
    """A check has nothing against the attempt."""


@dataclass(frozen=True)
class Rewrite:
    """A check allows the attempt with ``request`` in place of its own: the same method, in the same vendor mode."""

    request: NormalizedRequest


def composed(checks: Sequence[Check], attempt: Attempt) -> Attempt:
    """``attempt`` as ``checks``, given outermost first, leave it.

    Raises:
        GovernanceViolation: when a check denies it, in either pass.
        GovernanceUnavailable: when a check gives no valid answer, or still rewrites in the second pass.
    """
    for check in reversed(checks):
        answer = _answered(check, attempt)
        if isinstance(answer, Rewrite):
            attempt = _rewritten(attempt, answer.request)
    for check in checks:
        if isinstance(_answered(check, attempt), Rewrite):
            raise unavailable(attempt, CHECK_NOT_SETTLED)
    return attempt


def _answered(check: Check, attempt: Attempt) -> Allow | Rewrite:
    answer = undenied(check, attempt)
    if type(answer) is Allow or type(answer) is Rewrite:
        return answer
    raise unavailable(attempt, type(answer).__name__)


def _rewritten(attempt: Attempt, request: NormalizedRequest) -> Attempt:
    was = attempt.request
    if type(request) is not type(was) or getattr(request, "mode", None) != getattr(was, "mode", None):
        raise unavailable(attempt, CHECK_REWROTE_KIND)
    return replace(attempt, request=deepcopy(request))  # the check may keep its own, and change it later
