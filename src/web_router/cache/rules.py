"""The two rules a cache judges a call by, kept apart so :mod:`web_router.cache.cache` stays small: whether a
stored list serves the count a call wants, and whether an age is a number of seconds."""

from __future__ import annotations

import sys
from typing import Any

from web_router.constants_cache import MSG_CACHE_BAD_MAX_AGE
from web_router.types_cache import CacheEntry


def fits(entry: CacheEntry[Any], wanted: int | None) -> bool:
    """Whether a stored list serves ``wanted`` results: it holds that many, or the vendor had no more to give.

    A list shorter than the count it was fetched for is every result the vendor had, so it serves any count.
    A call that names no count is served a list fetched with none, since each takes the vendor's default.
    """
    held = getattr(entry.payload, "results", None)
    if held is None:
        return True
    if entry.requested is not None and len(held) < entry.requested:
        return True
    return entry.requested is None if wanted is None else len(held) >= wanted


def seconds(value: float, *, allow_zero: bool = False) -> float:
    """``value`` as a finite number of seconds, or :class:`ValueError`."""
    ok = not isinstance(value, bool) and isinstance(value, int | float) and 0 <= value <= sys.float_info.max
    if not ok or (value == 0 and not allow_zero):
        raise ValueError(MSG_CACHE_BAD_MAX_AGE.format(value=value))
    return float(value)
