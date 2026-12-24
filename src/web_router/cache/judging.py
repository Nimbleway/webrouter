"""Whether an entry a store holds may be served to a call: its tool, its age, the count it holds and the checks."""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from web_router.cache.lookup import CacheLookup
from web_router.cache.rules import fits
from web_router.constants_cache import CACHE_LOGGER, CACHE_REASON_GOVERNANCE
from web_router.constants_cache_messages import MSG_CACHE_CHECK_FAILED
from web_router.types_cache import CacheEntry, CacheInfo, CachePointer

if TYPE_CHECKING:
    from web_router.cache.checks import CacheCheck

logger = logging.getLogger(CACHE_LOGGER)

Found = list[CacheEntry[Any] | None]
"""What a store returned for each key asked, in order."""


def pointers(reads: list[CacheLookup], found: Found, now: float) -> list[CachePointer]:
    """The pointers worth following: one already too old for its call is not read through."""
    pairs = zip(reads, found, strict=True)
    return [entry for plan, entry in pairs if isinstance(entry, CachePointer) and _fresh(plan, entry, now)]


def judged(
    plans: list[CacheLookup],
    reads: list[CacheLookup],
    found: Found,
    targets: Mapping[str, CacheEntry[Any] | None],
    now: float,
    checks: Sequence[CacheCheck],
) -> list[CacheLookup]:
    """``plans``, each one of ``reads`` with the entry it may be served; ``targets`` are what the pointers led to."""
    done = {id(plan): _judge(plan, entry, targets, now, checks) for plan, entry in zip(reads, found, strict=True)}
    return [done.get(id(plan), plan) for plan in plans]


def _judge(
    plan: CacheLookup,
    entry: CacheEntry[Any] | None,
    targets: Mapping[str, CacheEntry[Any] | None],
    now: float,
    checks: Sequence[CacheCheck],
) -> CacheLookup:
    if isinstance(entry, CachePointer):
        entry = targets.get(entry.target)
    if entry is None or isinstance(entry, CachePointer) or not _serves(plan, entry, now):
        return plan
    if not _passes(entry, plan.params, checks):
        return replace(plan, info=CacheInfo(status="miss", reason=CACHE_REASON_GOVERNANCE))
    info = CacheInfo(
        status="hit",
        match="exact",
        age_s=round(max(0.0, now - entry.fetched_at.timestamp()), 3),
        fetched_at=entry.fetched_at,
        vendor=entry.vendor,
        layer=entry.layer,
    )
    return replace(plan, info=info, entry=entry)


def _passes(entry: CacheEntry[Any], params: Mapping[str, Any], checks: Sequence[CacheCheck]) -> bool:
    """Whether ``entry`` passes every check; one that raises fails closed, as a live response would be withheld."""
    for check in checks:
        try:
            if not check(entry, params):
                return False
        except Exception as exc:
            name = getattr(check, "__name__", type(check).__name__)  # never its repr, which may hold the call
            logger.warning(MSG_CACHE_CHECK_FAILED, name, type(exc).__name__)
            return False
    return True


def _serves(plan: CacheLookup, entry: CacheEntry[Any], now: float) -> bool:
    return entry.tool == plan.tool and _fresh(plan, entry, now) and fits(entry, plan.requested, plan.vendor)


def _fresh(plan: CacheLookup, entry: CacheEntry[Any], now: float) -> bool:
    return now - entry.fetched_at.timestamp() < plan.allowed_s
