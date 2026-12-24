"""A limit refusal: always 429 with its own codes, so a client never mistakes it for a spent budget."""

from __future__ import annotations

import math
from enum import StrEnum


class LimitCode(StrEnum):
    CONCURRENCY_LIMITED = "concurrency_limited"
    LANE_SATURATED = "lane_saturated"
    RATE_LIMITED = "rate_limited"


STATUS = 429
# One message per code, fixed here: no key, team or count the caller could probe for is echoed back.
MESSAGES = {
    LimitCode.CONCURRENCY_LIMITED: "too many calls are running at once for this {kind}; retry when one finishes",
    LimitCode.LANE_SATURATED: "too many calls are running at once on this team's {kind}; retry when one finishes",
    LimitCode.RATE_LIMITED: "too many calls were started this minute for this {kind}; retry after the given delay",
}


class LimitError(Exception):
    """Refused before any provider was called; ``retry_after`` is whole seconds, at least 1."""

    def __init__(self, code: LimitCode, kind: str, retry_after: float) -> None:
        self.code = code
        self.status = STATUS
        self.kind = kind
        self.message = MESSAGES[code].format(kind=kind)
        self.retry_after = max(1, math.ceil(retry_after))
        super().__init__(self.message)

    @property
    def details(self) -> dict[str, object]:
        return {"scope": self.kind, "retry_after": self.retry_after}
