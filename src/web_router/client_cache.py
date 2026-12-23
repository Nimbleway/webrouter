"""``cache=`` on the routers: the cache a router is built with, and the lookup around search, extract and answer.

Kept apart so ``client.py`` stops growing. A router has no cache unless it is given one: a
:class:`~web_router.cache.CacheStore` (an async one for :class:`~web_router.AsyncWebRouter`), a
:class:`~web_router.cache.Cache`, ``"memory"``, or a file path for a SQLite store. With ``use_environment``
and no ``cache=``, ``WEB_ROUTER_CACHE`` names one the same way, or a Redis URL. An opt-in cache keeps the
text of every query and page it stores, which a router without one never does.

The lookup runs before the call is routed, so a hit asks no router, reserves no budget and calls no vendor: it
is logged at zero cost from the ``cached`` source. A store built here from a path, a name or the environment is
closed with the router; a store or a cache passed in stays the caller's.
"""

from __future__ import annotations

import asyncio
from time import monotonic
from typing import TYPE_CHECKING, Any, Final, TypeVar, cast

from web_router._environment import env_value
from web_router.cache.cache import Cache, CacheLookup
from web_router.cache.caller import marked
from web_router.cache.opening import opened
from web_router.cache.pages import hits_only, merged_pages, page_params, paired, stored_under
from web_router.cache.rules import seconds
from web_router.cache.served import (
    permitted,
    permitted_pages,
    pinned_vendor,
    request_params,
    served,
)
from web_router.constants_cache import (
    CACHE_ENV,
    CACHE_REASON_STORE_ERROR,
    MSG_CACHE_BAD_ARG,
    MSG_CACHE_WANTS_ASYNC,
    MSG_CACHE_WANTS_SYNC,
)
from web_router.exceptions import ConfigurationError, DeadlineExceededError, ProviderError
from web_router.exceptions_budget import BudgetExceededError
from web_router.exceptions_typed import InvalidParameterError
from web_router.providers._page_vendors import PageVendors, noting_vendors
from web_router.types import ExtractedDocument, ExtractResponse
from web_router.types_cache_info import CacheInfo

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

_ResponseT = TypeVar("_ResponseT")

CacheArg = Any
"""What ``cache=`` takes: a store, a :class:`~web_router.cache.Cache`, ``"memory"``, a file path, or None."""


class _FromEnvironment:
    def __repr__(self) -> str:
        return f"<{CACHE_ENV}>"


_LIVE_FAILED = (ProviderError, DeadlineExceededError, BudgetExceededError)
"""What fetching an extract's misses may raise and still leave the pages the cache held to return."""

FROM_ENVIRONMENT: Final = _FromEnvironment()
"""``cache=``'s default: the cache ``WEB_ROUTER_CACHE`` names, when the router reads the environment; else none."""


class RouterCache:
    """The cache a router was built with, shared by both routers."""

    _cache: Cache | None
    _cache_owned: bool
    _async_cache = False

    def _bypassed(self, response: _ResponseT, reason: str) -> _ResponseT:
        """``response``, answered without the cache this router has, saying why; unchanged with no cache."""
        if self._cache is None:
            return response
        return cast("_ResponseT", marked(cast("Any", response), CacheInfo(status="bypass", reason=reason)))

    def _init_cache(self, cache: CacheArg, *, asynchronous: bool) -> None:
        """Build or take the router's cache; ``WEB_ROUTER_CACHE`` must be read in the router's environment."""
        self._cache, self._cache_owned = None, False
        named = env_value(CACHE_ENV) if cache is FROM_ENVIRONMENT else None
        if cache is FROM_ENVIRONMENT:
            cache = named or None
        if cache is None:
            return
        built = opened(cache, asynchronous, allow_redis=bool(named))
        self._cache_owned = built is not None
        store = built if built is not None else cache
        self._cache = store if isinstance(store, Cache) else Cache(_checked_store(store))
        if self._cache.is_async != asynchronous:
            raise ConfigurationError(_mismatch(type(self).__name__, self._cache.cache_store, asynchronous))

    def _close_cache(self) -> None:
        if self._cache is not None and self._cache_owned:
            self._cache.cache_store.close()

    def _discard_cache(self) -> None:
        """Close a store built here when the router that built it fails to be built: from sync code, either kind."""
        if self._cache is None or not self._cache_owned:
            return
        store = self._cache.cache_store
        closer = getattr(store, "close", None) or getattr(getattr(store, "sync", None), "close", None)
        if closer is not None:  # an async Redis client opens no connection until its first command
            closer()

    async def _aclose_cache(self) -> None:
        if self._cache is not None and self._cache_owned:
            await self._cache.cache_store.aclose()


class SyncCaching(RouterCache):
    if TYPE_CHECKING:

        def _spent(self, response: Any, method: str) -> Any: ...

    def _cached(
        self, tool: str, chain: Any, request: Any, max_age: float | None, run: Callable[[], _ResponseT]
    ) -> _ResponseT:
        """``run()``'s response, unless the cache holds one fresh enough for this call; stored when it may be."""
        checked_max_age(max_age)
        if self._cache is None:
            return run()
        started = monotonic()
        requested = getattr(request, "max_results", None)
        looked = self._cache.lookup(
            tool, request_params(chain, request), max_age=max_age, vendor=pinned_vendor(chain), requested=requested
        )
        looked = permitted(looked, tool, chain, request)
        hit = _hit(looked, request, started)
        if hit is not None:
            return cast("_ResponseT", self._spent(hit, tool))
        response: Any = run()
        return cast("_ResponseT", marked(response, self._cache.store(looked, response, response.provider)))

    def _cached_pages(
        self, chain: Any, request: Any, max_age: float | None, run: Callable[[Any], ExtractResponse]
    ) -> ExtractResponse:
        """An extract: each page the cache holds is served from it, and only the rest are fetched live."""
        checked_max_age(max_age)
        if self._cache is None:
            return run(request)
        started, (params, resolved) = monotonic(), page_params(chain, request)
        looked = self._cache.lookup_many("extract", params, max_age=max_age, vendor=pinned_vendor(chain))
        looked = permitted_pages(looked, chain, request)
        misses = [index for index, one in enumerate(looked) if not one.hit]
        missed = request.model_copy(update={"urls": [request.urls[i] for i in misses]})
        try:
            with noting_vendors() as vendors:
                live = run(missed) if misses else None
        except _LIVE_FAILED as exc:
            if len(misses) == len(looked):
                raise
            return cast(
                "ExtractResponse", self._spent(hits_only(request.urls, looked, misses, exc, started), "extract")
            )
        pairs = paired(request.urls, misses, live)
        stored: dict[int, CacheInfo] = {}
        for index, page in pairs.items():
            if live is not None:
                where = stored_under(self._cache, looked, params, index, page, resolved)
                stored[index] = said = self._cache.store(where, page, vendors.of(page, live.provider))
                if said.reason == CACHE_REASON_STORE_ERROR:  # asked once: a store that times out would do so per page
                    stored = dict.fromkeys(pairs, said) | stored
                    break
        merged = merged_pages(looked, live, pairs, stored, started)
        return self._spent(merged, "extract") if live is None else merged


class AsyncCaching(RouterCache):
    _async_cache = True

    if TYPE_CHECKING:

        def _spent(self, response: Any, method: str) -> Any: ...

    async def _acached(
        self, tool: str, chain: Any, request: Any, max_age: float | None, run: Callable[[], Awaitable[_ResponseT]]
    ) -> _ResponseT:
        """:meth:`SyncCaching._cached` on the async router."""
        checked_max_age(max_age)
        if self._cache is None:
            return await run()
        started = monotonic()
        requested = getattr(request, "max_results", None)
        looked = await self._cache.alookup(
            tool, request_params(chain, request), max_age=max_age, vendor=pinned_vendor(chain), requested=requested
        )
        looked = permitted(looked, tool, chain, request)
        hit = _hit(looked, request, started)
        if hit is not None:
            return cast("_ResponseT", self._spent(hit, tool))
        response: Any = await run()
        return cast("_ResponseT", marked(response, await self._cache.astore(looked, response, response.provider)))

    async def _acached_pages(
        self, chain: Any, request: Any, max_age: float | None, run: Callable[[Any], Awaitable[ExtractResponse]]
    ) -> ExtractResponse:
        """:meth:`SyncCaching._cached_pages` on the async router."""
        checked_max_age(max_age)
        if self._cache is None:
            return await run(request)
        started, (params, resolved) = monotonic(), page_params(chain, request)
        looked = await self._cache.alookup_many("extract", params, max_age=max_age, vendor=pinned_vendor(chain))
        looked = permitted_pages(looked, chain, request)
        misses = [index for index, one in enumerate(looked) if not one.hit]
        missed = request.model_copy(update={"urls": [request.urls[i] for i in misses]})
        try:
            with noting_vendors() as vendors:
                live = await run(missed) if misses else None
        except _LIVE_FAILED as exc:
            if len(misses) == len(looked):
                raise
            return cast(
                "ExtractResponse", self._spent(hits_only(request.urls, looked, misses, exc, started), "extract")
            )
        pairs = paired(request.urls, misses, live)
        stored: dict[int, CacheInfo] = {}
        under: dict[str | None, list[tuple[int, CacheLookup, ExtractedDocument]]] = {}
        for index, page in pairs.items():
            where = stored_under(self._cache, looked, params, index, page, resolved)
            under.setdefault(where.key, []).append((index, where, page))
        await asyncio.gather(*(self._astore_in_order(stored, same, vendors, live) for same in under.values()))
        merged = merged_pages(looked, live, pairs, stored, started)
        return self._spent(merged, "extract") if live is None else merged

    async def _astore_in_order(
        self,
        stored: dict[int, CacheInfo],
        pages: list[tuple[int, CacheLookup, ExtractedDocument]],
        vendors: PageVendors,
        live: ExtractResponse | None,
    ) -> None:
        """Store ``pages``, all under one key, one after another, so the last is what stays, as on the sync router."""
        for index, where, page in pages:
            if self._cache is not None and live is not None:
                stored[index] = await self._cache.astore(where, page, vendors.of(page, live.provider))


def _hit(looked: CacheLookup, request: Any, started: float) -> Any:
    return served(looked, request, round(monotonic() - started, 6)) if looked.hit else None


def checked_max_age(max_age: float | None) -> None:
    """Refuse a ``max_age`` that is not a number of seconds, cache or none, as ``timeout`` is refused."""
    try:
        if max_age is not None:
            seconds(max_age, allow_zero=True)
    except ValueError as exc:
        raise InvalidParameterError("max_age", str(exc)) from None


def _checked_store(store: Any) -> Any:
    if not all(callable(getattr(store, name, None)) for name in ("get_many", "set", "delete")):
        raise ConfigurationError(MSG_CACHE_BAD_ARG.format(value=type(store).__name__))
    return store


def _mismatch(router: str, store: Any, asynchronous: bool) -> str:
    message = MSG_CACHE_WANTS_ASYNC if asynchronous else MSG_CACHE_WANTS_SYNC
    return message.format(router=router, store=type(store).__name__)
