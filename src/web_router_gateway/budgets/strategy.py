"""How much one request holds before its first attempt: a replaceable strategy.

The baseline holds the whole fallback chain's worst case up front, capped by the per-call
limits left on the key and the caller, so a fallback never needs a second hold mid-request.
A per-attempt strategy can replace it behind the same protocol once measured against it.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

MSG_NEGATIVE_ESTIMATE = "an attempt's estimate cannot be negative: {estimate}"


class HoldStrategy(Protocol):
    def hold_for(self, chain: Sequence[int], caps: Sequence[int | None] = ()) -> int:
        """The micro-dollars to hold for a request whose fallback chain may cost ``chain``.

        ``caps`` are the per-call limits still open to this request (``None`` for no limit).
        The result can be zero: nothing to hold, or a cap already used up. :func:`reserve` takes
        only a positive hold, so a caller refuses a zero hold for a used-up cap with 402 itself.
        """
        ...


class WholeChainHold:
    """Hold every attempt in the chain at once: their sum, never more than the lowest cap."""

    def hold_for(self, chain: Sequence[int], caps: Sequence[int | None] = ()) -> int:
        if any(estimate < 0 for estimate in chain):
            raise ValueError(MSG_NEGATIVE_ESTIMATE.format(estimate=min(chain)))
        worst_case = sum(chain)
        limits = [cap for cap in caps if cap is not None]
        return max(0, min([worst_case, *limits]))
