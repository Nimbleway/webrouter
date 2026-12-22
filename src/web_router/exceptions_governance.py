"""The errors an attempt hook's ``admit`` raises for its call (:mod:`web_router.routing.attempt_hooks`).

Listed in the tree of :mod:`web_router.exceptions`, which does not import it. Each carries a stable :attr:`code`.
"""

from __future__ import annotations

from typing import ClassVar

from web_router.exceptions import WebRouterError


class GovernanceError(WebRouterError):
    """An ``admit`` hook stopped the call before the attempt it was asked about was sent."""

    code: ClassVar[str] = "governance_error"


class GovernanceViolation(GovernanceError):
    """An ``admit`` hook denied an attempt: the call stops, and no other backend is tried."""

    code: ClassVar[str] = "governance_violation"


class GovernanceUnavailable(GovernanceError):
    """An ``admit`` hook raised, gave no answer in time, or answered something other than ``True``, ``False`` or a
    ``Deny``: the call stops."""

    code: ClassVar[str] = "governance_unavailable"
