"""The error raised when Bay's policy blocks a call."""

from __future__ import annotations

from web_router.constants_bay import BAY_NO_REASON, MSG_BAY_BLOCKED
from web_router.exceptions import WebRouterError


class BayPolicyError(WebRouterError):
    """Bay's policy blocked the call or its results. Not retryable: a reworded call is blocked the same way."""

    kind = "policy"
    retryable = False

    def __init__(self, reason: object) -> None:
        # One line, so a reader that keeps only the first still gets the advice after it.
        text = " ".join(reason.split()) if isinstance(reason, str) else ""
        self.reason = text.rstrip(".") or BAY_NO_REASON
        super().__init__(MSG_BAY_BLOCKED.format(reason=self.reason))
