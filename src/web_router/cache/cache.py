""":class:`Cache`: a store, a scope, a freshness rule and the checks every hit passes, with :meth:`~Cache.lookup`
and :meth:`~Cache.store`, sync and async. A router built with ``cache=`` runs it around each search, extract and
answer; a service that calls its own vendor code calls the two around that call.

Freshness is checked on read: an entry is served only when it is younger than the smallest of the call's
``max_age``, the cache's own rule and the ceiling, and every entry is written with the ceiling as its time to
live, so one call's short ``max_age`` never shortens an entry another call would be served. ``max_age=0`` goes
live and still stores the response, if it is one that may be stored; if not, an earlier entry stays.

Caching never fails a call: a store that raises is logged, and the call goes live as it would with no cache.
"""

from __future__ import annotations

import inspect
import logging
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from web_router.cache.judging import judged, pointers
from web_router.cache.lookup import CacheLookup, address, planned, writes
from web_router.cache.rules import seconds as _seconds
from web_router.constants_cache import (
    CACHE_CEILING_S,
    CACHE_DEFAULT_MAX_AGE_S,
    CACHE_LOGGER,
    CACHE_REASON_STORE_ERROR,
    CACHE_REASON_TOO_LARGE,
)
from web_router.constants_cache_messages import (
    MSG_CACHE_STORE_FAILED,
)
from web_router.exceptions_cache import CacheEntryTooLargeError
from web_router.types_cache import CacheEntry, CacheInfo

if TYPE_CHECKING:
    from web_router.cache.checks import CacheCheck

logger = logging.getLogger(CACHE_LOGGER)

MaxAgeRule = float | Callable[[str, Mapping[str, Any]], float]
"""The oldest response the cache serves for a call: seconds, or a function of the tool and params giving them."""


def is_async_store(store: object) -> bool:
    """Whether ``store``'s methods are awaited: what tells an :class:`AsyncCacheStore` from a :class:`CacheStore`."""
    return inspect.iscoroutinefunction(getattr(store, "get_many", None))


class Cache:
    """A cache over ``store``: a :class:`~web_router.cache.CacheStore`, or an async one for the ``a*`` methods.

    Args:
        scope: The caller's scope -- a team, an agent, an account -- hashed into every key; None for none.
        max_age: The oldest response served when a call asks for nothing fresher: seconds, or a function of the
            tool and its params, so news can be kept shorter than other searches. 24 hours by default.
        ceiling_s: The longest an entry is kept, and the time to live it is written with.
        per_vendor: Keep one entry per vendor, so a call pinned to a vendor is served only that vendor's
            responses. Off, a pinned call is served any vendor's.
        written_by: The product or service that writes the entries, recorded on each.
        checks: What a stored response must pass before it is served, as a live one must
            (:mod:`web_router.cache.checks`); a hit that fails one goes live. :data:`DEFAULT_CHECKS` unless given.
        clock: The time now in seconds since the epoch, for tests; :func:`time.time` by default.
    """

    def __init__(
        self,
        store: Any,
        *,
        scope: str | None = None,
        max_age: MaxAgeRule = CACHE_DEFAULT_MAX_AGE_S,
        ceiling_s: float = CACHE_CEILING_S,
        per_vendor: bool = False,
        written_by: str | None = None,
        checks: Sequence[CacheCheck] | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.cache_store = store
        self.scope = scope
        self.max_age = max_age if callable(max_age) else _seconds(max_age, allow_zero=True)
        self.ceiling_s = _seconds(ceiling_s)
        self.per_vendor = per_vendor
        self.written_by = written_by
        self.is_async = is_async_store(store)
        self.checks = tuple(_default_checks() if checks is None else checks)
        self._clock = clock

    def lookup(self, tool: str, params: Mapping[str, Any], **call: Any) -> CacheLookup:
        """The entry a call may be served, if any; ``vendor`` pins one, ``requested`` is a result count.

        Its ``payload`` is as stored: the query as the call that fetched it spelled it, every result it holds and no
        cost. A router makes a hit its caller's; a service that calls this does so itself.
        """
        return self.lookup_many(tool, [params], **call)[0]

    def lookup_many(
        self,
        tool: str,
        params: Sequence[Mapping[str, Any]],
        *,
        max_age: float | None = None,
        vendor: str | None = None,
        requested: int | None = None,
    ) -> list[CacheLookup]:
        """One lookup per set of ``params`` -- an extract's pages, say -- in as few reads as the store allows."""
        plans, reads, now = self._plans(tool, params, max_age, vendor, requested)
        try:
            found = self._read([address(plan, self.per_vendor) for plan in reads])
            led = pointers(reads, found, now)
            followed = self._read([pointer.target for pointer in led])
            targets = dict(zip((pointer.target for pointer in led), followed, strict=True))
        except Exception as exc:  # a store that fails is a miss: caching never fails a call
            return self._failed(plans, reads, exc)
        return judged(plans, reads, found, targets, now, self.checks)

    def keyed(self, tool: str, params: Mapping[str, Any], *, vendor: str | None = None) -> CacheLookup:
        """Where a response to these params is stored, without reading the store: what :meth:`store` takes."""
        return planned(self, tool, params, None, vendor, None)

    def store(self, looked: CacheLookup, payload: Any, vendor: str) -> CacheInfo:
        """Store ``payload``, which ``vendor`` returned for ``looked``'s call, and say what the response reports.

        It is stored without what belonged to the call that fetched it -- its request id, raw payload and routing
        decision -- so no hit ever carries one caller's identity to another; a registered tool's own model is stored
        as given, so clear what is one caller's first. An empty response is not stored, nor one that is not what its
        key says: an answer the vendor stopped early, a page that is not the one asked for, or a search whose
        ``index`` is not the one named.
        """
        if looked.info.reason == CACHE_REASON_STORE_ERROR:
            return looked.info  # it just failed to be read: a call waits on a store that is down once, not twice
        try:
            kept = writes(self, looked, payload, vendor, self._now())  # inside: one that cannot be copied is not kept
            if kept is None:
                return looked.info
            for key, entry in kept:
                self.cache_store.set(key, entry, self.ceiling_s)
        except Exception as exc:
            return self._unstored(exc)
        return CacheInfo(status="miss", reason=looked.info.reason)

    async def alookup(self, tool: str, params: Mapping[str, Any], **call: Any) -> CacheLookup:
        """:meth:`lookup` on an async store."""
        return (await self.alookup_many(tool, [params], **call))[0]

    async def alookup_many(
        self,
        tool: str,
        params: Sequence[Mapping[str, Any]],
        *,
        max_age: float | None = None,
        vendor: str | None = None,
        requested: int | None = None,
    ) -> list[CacheLookup]:
        """:meth:`lookup_many` on an async store."""
        plans, reads, now = self._plans(tool, params, max_age, vendor, requested)
        try:
            found = await self._aread([address(plan, self.per_vendor) for plan in reads])
            led = pointers(reads, found, now)
            followed = await self._aread([pointer.target for pointer in led])
            targets = dict(zip((pointer.target for pointer in led), followed, strict=True))
        except Exception as exc:  # a store that fails is a miss: caching never fails a call
            return self._failed(plans, reads, exc)
        return judged(plans, reads, found, targets, now, self.checks)

    async def astore(self, looked: CacheLookup, payload: Any, vendor: str) -> CacheInfo:
        """:meth:`store` on an async store."""
        if looked.info.reason == CACHE_REASON_STORE_ERROR:
            return looked.info  # it just failed to be read: a call waits on a store that is down once, not twice
        try:
            kept = writes(self, looked, payload, vendor, self._now())  # inside: one that cannot be copied is not kept
            if kept is None:
                return looked.info
            for key, entry in kept:
                await self.cache_store.set(key, entry, self.ceiling_s)
        except Exception as exc:
            return self._unstored(exc)
        return CacheInfo(status="miss", reason=looked.info.reason)

    def _plans(
        self,
        tool: str,
        params: Sequence[Mapping[str, Any]],
        max_age: float | None,
        vendor: str | None,
        requested: int | None,
    ) -> tuple[list[CacheLookup], list[CacheLookup], float]:
        """One plan per set of params, those of them worth a read, and one instant, so a pointer is judged once."""
        plans = [planned(self, tool, one, max_age, vendor, requested) for one in params]
        return plans, [plan for plan in plans if plan.key is not None and plan.info.reason is None], self._clock()

    def _read(self, keys: list[str]) -> list[CacheEntry[Any] | None]:
        return list(self.cache_store.get_many(keys)) if keys else []

    async def _aread(self, keys: list[str]) -> list[CacheEntry[Any] | None]:
        return list(await self.cache_store.get_many(keys)) if keys else []

    def _failed(self, plans: list[CacheLookup], reads: list[CacheLookup], exc: Exception) -> list[CacheLookup]:
        logger.warning(MSG_CACHE_STORE_FAILED, type(exc).__name__)
        failed = CacheInfo(status="miss", reason=CACHE_REASON_STORE_ERROR)
        return [replace(plan, info=failed) if plan in reads else plan for plan in plans]

    def _now(self) -> datetime:
        return datetime.fromtimestamp(self._clock(), UTC)

    def _unstored(self, exc: Exception) -> CacheInfo:
        if isinstance(exc, CacheEntryTooLargeError):
            return CacheInfo(status="bypass", reason=CACHE_REASON_TOO_LARGE)
        logger.warning(MSG_CACHE_STORE_FAILED, type(exc).__name__)
        return CacheInfo(status="miss", reason=CACHE_REASON_STORE_ERROR)


def _default_checks() -> tuple[CacheCheck, ...]:
    # Imported here: the checks read the providers' safe_search tables, which import far more than a key does.
    from web_router.cache.checks import DEFAULT_CHECKS

    return DEFAULT_CHECKS
