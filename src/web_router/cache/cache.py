""":class:`Cache`: a store, a scope and a freshness rule, with :meth:`~Cache.lookup`, :meth:`~Cache.store` and
:meth:`~Cache.get_or_fetch`, sync and async. It works with or without a router.

Freshness is checked on read: an entry is served only when it is younger than the smallest of the call's
``max_age``, the cache's own rule and the ceiling, and every entry is written with the ceiling as its time to
live, so one call's short ``max_age`` never shortens an entry another call would be served. ``max_age=0`` goes
live and still stores the response.

Caching never fails a call: a store that raises is logged, and the call goes live as it would with no cache.
"""

from __future__ import annotations

import inspect
import logging
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel

from web_router.cache.caller import as_callers, held, marked
from web_router.cache.key import cache_key
from web_router.cache.rules import fits as _fits
from web_router.cache.rules import seconds as _seconds
from web_router.constants_cache import (
    CACHE_CEILING_S,
    CACHE_DEFAULT_MAX_AGE_S,
    CACHE_LOGGER,
    CACHE_REASON_GOVERNANCE,
    CACHE_REASON_MAX_AGE_0,
    CACHE_REASON_RULE_ERROR,
    CACHE_REASON_STORE_ERROR,
    CACHE_REASON_TOO_LARGE,
    CACHE_REASON_UNKEYABLE,
    MSG_CACHE_CHECK_FAILED,
    MSG_CACHE_RULE_FAILED,
    MSG_CACHE_STORE_FAILED,
)
from web_router.exceptions_cache import CacheEntryTooLargeError, UncacheableCallError
from web_router.types_cache import ENTRY_TYPES, CacheEntry, CacheInfo, CachePointer

if TYPE_CHECKING:
    from web_router.cache.checks import CacheCheck

logger = logging.getLogger(CACHE_LOGGER)

MaxAgeRule = float | Callable[[str, Mapping[str, Any]], float]
"""The oldest response the cache serves for a call: seconds, or a function of the tool and params giving them."""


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


@dataclass(frozen=True)
class CacheResult:
    """What :meth:`Cache.get_or_fetch` returns: the typed entry, stored or just fetched, and its ``cache`` block."""

    entry: CacheEntry[Any]
    info: CacheInfo

    @property
    def payload(self) -> Any:
        return self.entry.payload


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
        """The entry a call may be served, if any; ``vendor`` pins one, ``requested`` is a result count."""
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
        plans = [self._plan(tool, one, max_age, vendor, requested) for one in params]
        reads = [plan for plan in plans if plan.key is not None and plan.info.reason is None]
        now = self._clock()  # one instant per lookup, so a pointer is judged once
        try:
            found = self._read([self._address(plan) for plan in reads])
            pointers = self._pointers(reads, found, now)
            followed = self._read([pointer.target for pointer in pointers])
        except Exception as exc:  # a store that fails is a miss: caching never fails a call
            return [self._failed(plan, exc) if plan in reads else plan for plan in plans]
        return self._judged(plans, reads, found, dict(zip((p.target for p in pointers), followed, strict=True)), now)

    def keyed(self, tool: str, params: Mapping[str, Any], *, vendor: str | None = None) -> CacheLookup:
        """Where a response to these params is stored, without reading the store: what :meth:`store` takes."""
        return self._plan(tool, params, None, vendor, None)

    def store(self, looked: CacheLookup, payload: Any, vendor: str) -> CacheInfo:
        """Store ``payload``, which ``vendor`` returned for ``looked``'s call, and say what the response reports."""
        writes = self._writes(looked, payload, vendor)
        if writes is None:
            return looked.info
        try:
            for key, entry in writes:
                self.cache_store.set(key, entry, self.ceiling_s)
        except Exception as exc:
            return self._unstored(exc)
        return CacheInfo(status="miss", reason=looked.info.reason)

    def get_or_fetch(self, tool: str, params: Mapping[str, Any], fetch: Callable[[], Any], **call: Any) -> CacheResult:
        """The stored response for this call when one is fresh enough, else ``fetch()``'s, stored.

        ``fetch`` returns the response; its vendor is read from its ``provider``, or pass ``vendor_of``.
        """
        vendor_of: Callable[[Any], str] = call.pop("vendor_of", _provider_of)
        started = time.monotonic()
        looked = self.lookup(tool, params, **call)
        if looked.entry is not None:
            return self._hit_result(looked, started)
        payload = fetch()
        info = self.store(looked, held(payload), vendor_of(payload))
        return self._fetched_result(looked, payload, vendor_of(payload), info)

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
        plans = [self._plan(tool, one, max_age, vendor, requested) for one in params]
        reads = [plan for plan in plans if plan.key is not None and plan.info.reason is None]
        now = self._clock()
        try:
            found = await self._aread([self._address(plan) for plan in reads])
            pointers = self._pointers(reads, found, now)
            followed = await self._aread([pointer.target for pointer in pointers])
        except Exception as exc:
            return [self._failed(plan, exc) if plan in reads else plan for plan in plans]
        return self._judged(plans, reads, found, dict(zip((p.target for p in pointers), followed, strict=True)), now)

    async def astore(self, looked: CacheLookup, payload: Any, vendor: str) -> CacheInfo:
        """:meth:`store` on an async store."""
        writes = self._writes(looked, payload, vendor)
        if writes is None:
            return looked.info
        try:
            for key, entry in writes:
                await self.cache_store.set(key, entry, self.ceiling_s)
        except Exception as exc:
            return self._unstored(exc)
        return CacheInfo(status="miss", reason=looked.info.reason)

    async def aget_or_fetch(
        self, tool: str, params: Mapping[str, Any], fetch: Callable[[], Awaitable[Any]], **call: Any
    ) -> CacheResult:
        """:meth:`get_or_fetch` on an async store, awaiting ``fetch()``."""
        vendor_of: Callable[[Any], str] = call.pop("vendor_of", _provider_of)
        started = time.monotonic()
        looked = await self.alookup(tool, params, **call)
        if looked.entry is not None:
            return self._hit_result(looked, started)
        payload = await fetch()
        info = await self.astore(looked, held(payload), vendor_of(payload))
        return self._fetched_result(looked, payload, vendor_of(payload), info)

    def _hit_result(self, looked: CacheLookup, started: float) -> CacheResult:
        """A hit made the caller's: its query, no other caller's identity, a zero cost, its ``cache`` block."""
        entry = looked.entry
        assert entry is not None
        query = looked.params.get("query")
        elapsed = round(time.monotonic() - started, 6)
        payload = as_callers(
            entry.payload,
            looked.info,
            query=query if isinstance(query, str) else None,
            wanted=looked.requested,
            elapsed_s=elapsed,
        )
        return CacheResult(entry.model_copy(update={"payload": payload}), looked.info)

    def _fetched_result(self, looked: CacheLookup, payload: Any, vendor: str, info: CacheInfo) -> CacheResult:
        mine = marked(payload, info) if isinstance(payload, BaseModel) else payload
        return CacheResult(self._entry(looked.tool, mine, vendor, looked.requested), info)

    def _plan(
        self, tool: str, params: Mapping[str, Any], max_age: float | None, vendor: str | None, requested: int | None
    ) -> CacheLookup:
        asked = self.ceiling_s if max_age is None else _seconds(max_age, allow_zero=True)
        try:
            key = cache_key(tool, params, scope=self.scope)
        except UncacheableCallError as exc:
            return CacheLookup(CacheInfo(status="bypass", reason=exc.reason), tool=tool)
        except ValueError:
            return CacheLookup(CacheInfo(status="bypass", reason=CACHE_REASON_UNKEYABLE), tool=tool)
        configured = self._configured(tool, params)
        if configured is None:
            return CacheLookup(CacheInfo(status="bypass", reason=CACHE_REASON_RULE_ERROR), tool=tool)
        reason = CACHE_REASON_MAX_AGE_0 if asked == 0 else None
        info = CacheInfo(status="miss", reason=reason)
        allowed = min(self.ceiling_s, configured, asked)
        return CacheLookup(info, key, None, tool, vendor, requested, allowed, params)

    def _configured(self, tool: str, params: Mapping[str, Any]) -> float | None:
        """The cache's own rule for this call, or None when a rule function failed: the call then goes live."""
        rule = self.max_age
        if not callable(rule):
            return rule
        try:
            return _seconds(rule(tool, params), allow_zero=True)
        except Exception as exc:  # a caller's rule that fails is a bypass: caching never fails a call
            logger.warning(MSG_CACHE_RULE_FAILED, type(exc).__name__)
            return None

    def _address(self, plan: CacheLookup) -> str:
        pinned = self.per_vendor and plan.vendor is not None
        return f"{plan.key}:{plan.vendor}" if pinned else str(plan.key)

    def _read(self, keys: list[str]) -> list[CacheEntry[Any] | None]:
        return list(self.cache_store.get_many(keys)) if keys else []

    async def _aread(self, keys: list[str]) -> list[CacheEntry[Any] | None]:
        return list(await self.cache_store.get_many(keys)) if keys else []

    def _pointers(
        self, reads: list[CacheLookup], found: list[CacheEntry[Any] | None], now: float
    ) -> list[CachePointer]:
        """The pointers worth following: one already too old for its call is not read through."""
        pairs = zip(reads, found, strict=True)
        return [entry for plan, entry in pairs if isinstance(entry, CachePointer) and self._fresh(plan, entry, now)]

    def _judged(
        self,
        plans: list[CacheLookup],
        reads: list[CacheLookup],
        found: list[CacheEntry[Any] | None],
        targets: dict[str, CacheEntry[Any] | None],
        now: float,
    ) -> list[CacheLookup]:
        judged = {id(plan): self._judge(plan, entry, targets, now) for plan, entry in zip(reads, found, strict=True)}
        return [judged.get(id(plan), plan) for plan in plans]

    def _judge(
        self, plan: CacheLookup, entry: CacheEntry[Any] | None, targets: dict[str, Any], now: float
    ) -> CacheLookup:
        if isinstance(entry, CachePointer):
            entry = targets.get(entry.target)
        if entry is None or isinstance(entry, CachePointer) or not self._serves(plan, entry, now):
            return plan
        if not self._checked(entry, plan.params):
            return replace(plan, info=CacheInfo(status="miss", reason=CACHE_REASON_GOVERNANCE))
        age = max(0.0, now - entry.fetched_at.timestamp())
        info = CacheInfo(
            status="hit",
            match="exact",
            age_s=round(age, 3),
            fetched_at=entry.fetched_at,
            vendor=entry.vendor,
            layer=entry.layer,
        )
        return replace(plan, info=info, entry=entry)

    def _checked(self, entry: CacheEntry[Any], params: Mapping[str, Any]) -> bool:
        """Whether ``entry`` passes every check; one that raises fails closed, as a live response would be withheld."""
        for check in self.checks:
            try:
                if not check(entry, params):
                    return False
            except Exception as exc:
                logger.warning(MSG_CACHE_CHECK_FAILED, type(exc).__name__)
                return False
        return True

    def _serves(self, plan: CacheLookup, entry: CacheEntry[Any], now: float) -> bool:
        return entry.tool == plan.tool and self._fresh(plan, entry, now) and _fits(entry, plan.requested)

    def _fresh(self, plan: CacheLookup, entry: CacheEntry[Any], now: float) -> bool:
        return now - entry.fetched_at.timestamp() < plan.allowed_s

    def _writes(self, looked: CacheLookup, payload: Any, vendor: str) -> list[tuple[str, CacheEntry[Any]]] | None:
        if looked.key is None or looked.info.status == "bypass":
            return None
        entry = self._entry(looked.tool, payload, vendor, looked.requested)
        if not self.per_vendor:
            return [(looked.key, entry)]
        target = f"{looked.key}:{vendor}"
        pointer = CachePointer(vendor=vendor, fetched_at=entry.fetched_at, target=target, scope=self.scope)
        return [(target, entry), (looked.key, pointer)]

    def _entry(self, tool: str, payload: Any, vendor: str, requested: int | None) -> CacheEntry[Any]:
        kind = ENTRY_TYPES.get(tool, CacheEntry[Any])
        fetched_at = datetime.fromtimestamp(self._clock(), UTC)
        fields = {"vendor": vendor, "fetched_at": fetched_at, "requested": requested, "payload": payload}
        if kind is CacheEntry[Any]:
            fields["tool"] = tool
        return kind(**fields, scope=self.scope, written_by=self.written_by)

    def _failed(self, plan: CacheLookup, exc: Exception) -> CacheLookup:
        logger.warning(MSG_CACHE_STORE_FAILED, type(exc).__name__)
        return replace(plan, info=CacheInfo(status="miss", reason=CACHE_REASON_STORE_ERROR))

    def _unstored(self, exc: Exception) -> CacheInfo:
        if isinstance(exc, CacheEntryTooLargeError):
            return CacheInfo(status="bypass", reason=CACHE_REASON_TOO_LARGE)
        logger.warning(MSG_CACHE_STORE_FAILED, type(exc).__name__)
        return CacheInfo(status="miss", reason=CACHE_REASON_STORE_ERROR)


def _default_checks() -> tuple[CacheCheck, ...]:
    # Imported here: the checks read the providers' safe_search tables, which import far more than a key does.
    from web_router.cache.checks import DEFAULT_CHECKS

    return DEFAULT_CHECKS


def _provider_of(payload: Any) -> str:
    return str(payload.provider)
