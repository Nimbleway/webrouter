"""One lookup: what a call needs before the store is read, what it found, and what a response to it is written as."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any

from web_router.cache.caller import held, storable
from web_router.cache.key import cache_key
from web_router.cache.rules import seconds
from web_router.constants_cache import (
    CACHE_LOGGER,
    CACHE_REASON_MAX_AGE_0,
    CACHE_REASON_RULE_ERROR,
    CACHE_REASON_UNKEYABLE,
)
from web_router.constants_cache_messages import MSG_CACHE_RULE_FAILED
from web_router.exceptions_cache import UncacheableCallError
from web_router.types_cache import ENTRY_TYPES, CacheEntry, CacheInfo, CachePointer

if TYPE_CHECKING:
    from web_router.cache.cache import Cache

logger = logging.getLogger(CACHE_LOGGER)


@dataclass(frozen=True)
class CacheLookup:
    """What a lookup found: ``entry`` on a hit, and the ``cache`` block a response reports either way."""

    info: CacheInfo
    key: str | None = None
    entry: CacheEntry[Any] | None = None
    tool: str = field(default="", repr=False)
    vendor: str | None = field(default=None, repr=False)
    requested: int | None = field(default=None, repr=False)
    allowed_s: float = field(default=0.0, repr=False)
    params: Mapping[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @property
    def hit(self) -> bool:
        return self.entry is not None


def planned(
    cache: Cache,
    tool: str,
    params: Mapping[str, Any],
    max_age: float | None,
    vendor: str | None,
    requested: int | None,
) -> CacheLookup:
    """What a call needs before the store is read: its key and the oldest entry it takes, or why it bypasses."""
    asked = cache.ceiling_s if max_age is None else seconds(max_age, allow_zero=True)
    try:
        key = cache_key(tool, params, scope=cache.scope)
    except UncacheableCallError as exc:
        return CacheLookup(CacheInfo(status="bypass", reason=exc.reason), tool=tool)
    except ValueError:
        return CacheLookup(CacheInfo(status="bypass", reason=CACHE_REASON_UNKEYABLE), tool=tool)
    configured = _configured(cache, tool, params)
    if configured is None:
        return CacheLookup(CacheInfo(status="bypass", reason=CACHE_REASON_RULE_ERROR), tool=tool)
    info = CacheInfo(status="miss", reason=CACHE_REASON_MAX_AGE_0 if asked == 0 else None)
    allowed = min(cache.ceiling_s, configured, asked)
    return CacheLookup(info, key, None, tool, vendor, requested, allowed, params)


def _configured(cache: Cache, tool: str, params: Mapping[str, Any]) -> float | None:
    """The cache's own rule for this call, or None when a rule function failed: the call then goes live."""
    rule = cache.max_age
    if not callable(rule):
        return rule
    try:
        return seconds(rule(tool, params), allow_zero=True)
    except Exception as exc:  # a caller's rule that fails is a bypass: caching never fails a call
        logger.warning(MSG_CACHE_RULE_FAILED, type(exc).__name__)
        return None


def address(plan: CacheLookup, per_vendor: bool) -> str:
    """Where ``plan``'s response is read: its key, or its pinned vendor's own entry under it."""
    return f"{plan.key}:{plan.vendor}" if per_vendor and plan.vendor is not None else str(plan.key)


def writes(
    cache: Cache, looked: CacheLookup, payload: Any, vendor: str, now: datetime
) -> list[tuple[str, CacheEntry[Any]]] | None:
    """The entries ``cache`` keeps for ``payload``, which ``vendor`` returned at ``now``; None when it keeps none."""
    if looked.key is None or not storable(payload, looked.params):
        return None
    kind = ENTRY_TYPES.get(looked.tool, CacheEntry[Any])
    kept = held(payload, looked.params.get("url"))
    fields = {"vendor": vendor, "fetched_at": now, "requested": looked.requested, "payload": kept}
    if kind is CacheEntry[Any]:
        fields["tool"] = looked.tool
    entry = kind(**fields, scope=cache.scope, written_by=cache.written_by)
    if not cache.per_vendor:
        return [(looked.key, entry)]
    target = f"{looked.key}:{vendor}"
    return [
        (target, entry),
        (looked.key, CachePointer(vendor=vendor, fetched_at=now, target=target, scope=cache.scope)),
    ]
