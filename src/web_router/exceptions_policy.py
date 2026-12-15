"""The error a policy hook raises to refuse a call or its results."""

from __future__ import annotations

from web_router.constants_policy import MSG_POLICY_BLOCKED, MSG_POLICY_UNAVAILABLE, POLICY_NO_REASON
from web_router.exceptions import WebRouterError


class PolicyError(WebRouterError):
    """A policy refused the call or its results. Not retryable: a reworded call is refused the same way."""

    kind = "policy"
    retryable = False

    def __init__(self, reason: object) -> None:
        # One line, so a reader that keeps only the first still gets the advice after it.
        text = " ".join(reason.split()) if isinstance(reason, str) else ""
        self.reason = text.rstrip(".") or POLICY_NO_REASON
        super().__init__(MSG_POLICY_BLOCKED.format(reason=self.reason))


class PolicyUnavailableError(WebRouterError):
    """The policy service gave no decision -- a timeout, an error, an answer without one -- so the call is refused."""

    retryable = True

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(MSG_POLICY_UNAVAILABLE.format(reason=reason))
