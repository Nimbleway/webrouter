"""What a :class:`~.contract.Budget` cap must be. Imports nothing of ours."""

from __future__ import annotations

import math


def _finite_cap(value: object) -> bool:
    """A real number, finite as a float, and not negative."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return False
    try:
        return math.isfinite(float(value)) and value >= 0
    except OverflowError:  # an int too large for a float, such as 10**400
        return False
