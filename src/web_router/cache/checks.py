"""Governance on hits: the checks a stored response must pass before it is served, as a live one must.

A check is any function of the stored entry and the call's params that returns whether the entry may be served
to this call; one that returns False, or raises, sends the call live. :class:`~web_router.cache.Cache` runs
:data:`DEFAULT_CHECKS` unless given its own, so a service can add the checks it applies to live responses --
domain rules on structured output, say -- with ``Cache(store, checks=(*DEFAULT_CHECKS, its_check))``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from web_router.providers._safe_search import table_of
from web_router.providers._safe_search_served import _weaker
from web_router.types_cache import CacheEntry

CacheCheck = Callable[[CacheEntry[Any], Mapping[str, Any]], bool]
"""Whether a stored entry may be served to a call with these params."""


def safe_search_holds(entry: CacheEntry[Any], params: Mapping[str, Any]) -> bool:
    """Whether a stored response honours the call's ``safe_search``, as the vendor's echo said when it was live.

    A live response whose vendor echoed a weaker setting than the one sent is withheld before it is ever stored,
    so this holds for every entry a built-in router wrote; another writer's entry is checked all the same.
    """
    level = params.get("safe_search")
    record = getattr(entry.payload, "safe_search", None)
    if level is None or record is None:
        return True
    table = table_of(entry.vendor)
    weaker = table is not None and record.confirmed is not None and _weaker(table, record)
    return bool(record.requested == level and not weaker)


DEFAULT_CHECKS: tuple[CacheCheck, ...] = (safe_search_holds,)
"""What every hit is checked against unless a cache is given its own checks."""
