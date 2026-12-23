"""The two rules a cache judges a call by, kept apart so :mod:`web_router.cache.cache` stays small: whether a
stored list serves the count a call wants, and whether an age is a number of seconds."""

from __future__ import annotations

import sys
from typing import Any

from web_router.constants_cache_messages import MSG_CACHE_BAD_MAX_AGE
from web_router.types_cache import CacheEntry


def fits(entry: CacheEntry[Any], wanted: int | None, vendor: str | None = None) -> bool:
    """Whether a stored list serves ``wanted`` results to a call pinned to ``vendor``, or to one that names none.

    One that holds that many does. A shorter one is still the answer to a call for no more than it was fetched for,
    since a vendor often returns 8 of 10 and would again; it may also be all that vendor ever returns, so a call for
    more, or one pinned to another vendor, goes live. A call that names no count is served a list fetched with none,
    since each takes the vendor's default.
    """
    held = getattr(entry.payload, "results", None)
    if held is None:
        return True
    if wanted is None:
        return entry.requested is None
    short = entry.requested is not None and wanted <= entry.requested and vendor in (None, entry.vendor)
    return len(held) >= wanted or short


def seconds(value: float, *, allow_zero: bool = False) -> float:
    """``value`` as a finite number of seconds, or :class:`ValueError`."""
    ok = not isinstance(value, bool) and isinstance(value, int | float) and 0 <= value <= sys.float_info.max
    if not ok or (value == 0 and not allow_zero):
        raise ValueError(MSG_CACHE_BAD_MAX_AGE.format(value=value))
    return float(value)
