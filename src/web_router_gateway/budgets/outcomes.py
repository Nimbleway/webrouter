"""What admission decided, and the HTTP refusal a caller gets when it was not admitted."""

from __future__ import annotations

import enum
from collections.abc import Callable
from dataclasses import dataclass

Checkpoint = Callable[[str], None] | None
"""Called at named points inside a ledger transaction; raising there stands in for a crash."""

# Retry-After is a hint: a hold usually settles within seconds, and its expiry is only an upper bound.
MIN_RETRY_AFTER_SECONDS = 1
MAX_RETRY_AFTER_SECONDS = 30


class Outcome(enum.Enum):
    ADMITTED = "admitted"
    BUDGET_EXCEEDED = "budget_exceeded"
    """A hard window cannot fit the hold even with no holds outstanding: do not retry."""
    TEMPORARILY_RESERVED = "budget_temporarily_reserved"
    """Outstanding holds take the room; retryable once some settle or release."""
    REPLAYED = "replayed"
    """The reservation id already exists: nothing new is held, so nothing new may be dispatched."""


@dataclass(frozen=True)
class Admission:
    outcome: Outcome
    retry_after: int | None = None
    """Seconds to wait before retrying, set only for ``TEMPORARILY_RESERVED``."""


@dataclass(frozen=True)
class Refusal:
    """The response for a refused admission: status, error code and headers."""

    status: int
    code: str
    retryable: bool
    headers: dict[str, str]


def refusal(admission: Admission) -> Refusal | None:
    """402 for a budget that is spent, 429 with Retry-After while holds are in the way, else ``None``."""
    if admission.outcome is Outcome.BUDGET_EXCEEDED:
        return Refusal(402, Outcome.BUDGET_EXCEEDED.value, retryable=False, headers={})
    if admission.outcome is Outcome.TEMPORARILY_RESERVED:
        delay = admission.retry_after or MIN_RETRY_AFTER_SECONDS
        return Refusal(429, Outcome.TEMPORARILY_RESERVED.value, retryable=True, headers={"Retry-After": str(delay)})
    return None


def retry_after(earliest_expiry: int | None, now: int) -> int:
    """Seconds until the first blocking hold expires, kept between one second and half a minute."""
    if earliest_expiry is None:
        return MIN_RETRY_AFTER_SECONDS
    return max(MIN_RETRY_AFTER_SECONDS, min(MAX_RETRY_AFTER_SECONDS, earliest_expiry - now))


def checkpoint(hook: Checkpoint, point: str) -> None:
    if hook is not None:
        hook(point)
