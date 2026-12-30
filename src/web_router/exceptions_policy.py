"""The errors a policy hook raises to refuse a call or its results.

Each is the :class:`~web_router.GovernanceError` of the attempt it was checked for, so it reaches the caller as
raised, whichever backend loop it passed through (:mod:`web_router.routing.attempt_hooks`).
"""

from __future__ import annotations

from web_router.constants_policy import MSG_POLICY_BLOCKED, MSG_POLICY_UNAVAILABLE, POLICY_NO_REASON
from web_router.exceptions import ConfigurationError
from web_router.exceptions_governance import GovernanceUnavailable, GovernanceViolation


class PolicyError(GovernanceViolation):
    """A policy refused the call or its results. Not retryable: a reworded call is refused the same way."""

    kind = "policy"
    retryable = False

    def __init__(self, reason: object) -> None:
        # One line, so a reader that keeps only the first still gets the advice after it.
        text = " ".join(reason.split()) if isinstance(reason, str) else ""
        self.reason = text.rstrip(".") or POLICY_NO_REASON
        super().__init__(MSG_POLICY_BLOCKED.format(reason=self.reason))


class PolicyUnavailableError(GovernanceUnavailable):
    """The policy service gave no decision -- a timeout, an error, an answer without one -- so the call is refused."""

    retryable = True

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(MSG_POLICY_UNAVAILABLE.format(reason=reason))


class PolicyConfigurationError(ConfigurationError, GovernanceUnavailable):
    """The policy service refused the check itself, its key or its URL: the call stops, whatever ``fail_open`` says."""
