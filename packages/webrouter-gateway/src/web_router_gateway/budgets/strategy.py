"""How much a request holds before each attempt: a replaceable strategy.

The Gateway holds one attempt at a time, capped by the per-call limits left on the key and
the caller; a fallback takes a hold of its own before it runs.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

MSG_NEGATIVE_ESTIMATE = "an attempt's estimate cannot be negative: {estimate}"


class HoldStrategy(Protocol):
    def hold_for(self, chain: Sequence[int], caps: Sequence[int | None] = ()) -> int:
        """The micro-dollars to hold before the next attempt; ``chain`` lists it first, then its fallbacks.

        ``caps`` are the per-call limits still open to this request (``None`` for no limit).
        The result can be zero: nothing to hold, or a cap already used up. :func:`reserve` takes
        only a positive hold, so a caller refuses a zero hold for a used-up cap with 402 itself.
        """
        ...


class PerAttemptHold:
    """Hold only the attempt about to run: its estimate, never more than the lowest cap."""

    def hold_for(self, chain: Sequence[int], caps: Sequence[int | None] = ()) -> int:
        if any(estimate < 0 for estimate in chain):
            raise ValueError(MSG_NEGATIVE_ESTIMATE.format(estimate=min(chain)))
        attempt = chain[0] if chain else 0
        limits = [cap for cap in caps if cap is not None]
        return max(0, min([attempt, *limits]))
