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

import os
from dataclasses import replace
from time import monotonic
from typing import TYPE_CHECKING, Any, Final, TypeVar, cast

from web_router._environment import env_value
from web_router.cache.cache import Cache, CacheLookup
from web_router.cache.served import (
    held,
    marked,
    page_storable,
    pinned_vendor,
    request_params,
    served,
    served_page,
    storable,
)
from web_router.constants_cache import (
    CACHE_ENV,
    CACHE_ENV_MEMORY,
    CACHE_PROVIDER,
    CACHE_REASON_GOVERNANCE,
    CACHE_REDIS_SCHEMES,
    MSG_CACHE_BAD_ARG,
    MSG_CACHE_SYNC_ASYNC,
)
from web_router.constants_cost import COST_CACHED
from web_router.exceptions import ConfigurationError
from web_router.types import ExtractedDocument, ExtractResponse
from web_router.types_cache_info import CacheInfo
from web_router.types_cost import CostSource

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

_ResponseT = TypeVar("_ResponseT")

CacheArg = Any
"""What ``cache=`` takes: a store, a :class:`~web_router.cache.Cache`, ``"memory"``, a file path, or None."""


class _FromEnvironment:
    def __repr__(self) -> str:
        return f"<{CACHE_ENV}>"


FROM_ENVIRONMENT: Final = _FromEnvironment()
"""``cache=``'s default: the cache ``WEB_ROUTER_CACHE`` names, when the router reads the environment; else none."""


class RouterCache:
    """The cache a router was built with, shared by both routers."""

    _cache: Cache | None
    _cache_owned: bool
    _async_cache = False

    def _init_cache(self, cache: CacheArg, *, asynchronous: bool) -> None:
        """Build or take the router's cache; ``WEB_ROUTER_CACHE`` must be read in the router's environment."""
        self._cache, self._cache_owned = None, False
        named = env_value(CACHE_ENV) if cache is FROM_ENVIRONMENT else None
        if cache is FROM_ENVIRONMENT:
            cache = named or None
        if cache is None:
            return
        built = _store_named(cache, asynchronous, allow_redis=bool(named))
        self._cache_owned = built is not None
        store = built if built is not None else cache
        self._cache = store if isinstance(store, Cache) else Cache(_checked_store(store))
        if self._cache.is_async != asynchronous:
            raise ConfigurationError(_mismatch(type(self).__name__, self._cache.cache_store, asynchronous))

    def _close_cache(self) -> None:
        if self._cache is not None and self._cache_owned:
            self._cache.cache_store.close()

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
        if self._cache is None:
            return run()
        started = monotonic()
        requested = getattr(request, "max_results", None)
        looked = self._cache.lookup(
            tool, request_params(chain, request), max_age=max_age, vendor=pinned_vendor(chain), requested=requested
        )
        hit = _hit(looked, request, started)
        if hit is not None:
            return cast("_ResponseT", self._spent(hit, tool))
        response: Any = run()
        return cast("_ResponseT", self._stored(looked, response))

    def _stored(self, looked: CacheLookup, response: Any) -> Any:
        """``response``, stored when it may be, with the ``cache`` block that says so."""
        if self._cache is None or not storable(response):
            return marked(response, _unserved(looked).info)
        return marked(response, self._cache.store(_unserved(looked), held(response), response.provider))

    def _cached_pages(
        self, chain: Any, request: Any, max_age: float | None, run: Callable[[Any], ExtractResponse]
    ) -> ExtractResponse:
        """An extract: each page the cache holds is served from it, and only the rest are fetched live."""
        if self._cache is None:
            return run(request)
        started, (params, resolved) = monotonic(), _page_params(chain, request)
        looked = self._cache.lookup_many("extract", params, max_age=max_age, vendor=pinned_vendor(chain))
        misses = [url for url, one in zip(request.urls, looked, strict=True) if not one.hit]
        live = run(request.model_copy(update={"urls": misses})) if misses else None
        stored = {
            url: self._cache.store(one, held(page), vendor)
            for url, one, page, vendor in _to_store(request.urls, looked, live, resolved)
        }
        merged = _merged(request.urls, looked, live, stored, started)
        return self._spent(merged, "extract") if live is None else merged


class AsyncCaching(RouterCache):
    _async_cache = True

    if TYPE_CHECKING:

        def _spent(self, response: Any, method: str) -> Any: ...

    async def _acached(
        self, tool: str, chain: Any, request: Any, max_age: float | None, run: Callable[[], Awaitable[_ResponseT]]
    ) -> _ResponseT:
        """:meth:`SyncCaching._cached` on the async router."""
        if self._cache is None:
            return await run()
        started = monotonic()
        requested = getattr(request, "max_results", None)
        looked = await self._cache.alookup(
            tool, request_params(chain, request), max_age=max_age, vendor=pinned_vendor(chain), requested=requested
        )
        hit = _hit(looked, request, started)
        if hit is not None:
            return cast("_ResponseT", self._spent(hit, tool))
        response: Any = await run()
        if not storable(response):
            return cast("_ResponseT", marked(response, _unserved(looked).info))
        info = await self._cache.astore(_unserved(looked), held(response), response.provider)
        return cast("_ResponseT", marked(response, info))

    async def _acached_pages(
        self, chain: Any, request: Any, max_age: float | None, run: Callable[[Any], Awaitable[ExtractResponse]]
    ) -> ExtractResponse:
        """:meth:`SyncCaching._cached_pages` on the async router."""
        if self._cache is None:
            return await run(request)
        started, (params, resolved) = monotonic(), _page_params(chain, request)
        looked = await self._cache.alookup_many("extract", params, max_age=max_age, vendor=pinned_vendor(chain))
        misses = [url for url, one in zip(request.urls, looked, strict=True) if not one.hit]
        live = await run(request.model_copy(update={"urls": misses})) if misses else None
        stored = {
            url: await self._cache.astore(one, held(page), vendor)
            for url, one, page, vendor in _to_store(request.urls, looked, live, resolved)
        }
        merged = _merged(request.urls, looked, live, stored, started)
        return self._spent(merged, "extract") if live is None else merged


def _hit(looked: CacheLookup, request: Any, started: float) -> Any:
    return served(looked, request, round(monotonic() - started, 6)) if looked.hit else None


def _unserved(looked: CacheLookup) -> CacheLookup:
    """``looked`` as a miss: a hit the checks refused is fetched live and stored over."""
    if not looked.hit:
        return looked
    return replace(looked, entry=None, info=CacheInfo(status="miss", reason=CACHE_REASON_GOVERNANCE))


def _page_params(chain: Any, request: Any) -> tuple[list[dict[str, Any]], str]:
    """One set of params per URL, keyed under the format the backend returns when the call names none."""
    params = request_params(chain, request)
    params.pop("urls")
    params["format"] = resolved = chain.format_of(request)
    return [{**params, "url": url} for url in request.urls], resolved


def _to_store(
    urls: list[str], looked: list[CacheLookup], live: ExtractResponse | None, resolved: str
) -> list[tuple[str, CacheLookup, ExtractedDocument, str]]:
    """The live pages that may be stored, each with the lookup of the URL it was asked for, and its vendor.

    A page is stored under the format it holds, which is the one it was keyed by; one in another format is not.
    """
    if live is None:
        return []
    pages = {page.url: page for page in live.documents if page_storable(page) and page.format == resolved}
    return [
        (url, one, pages[url], live.provider)
        for url, one in zip(urls, looked, strict=True)
        if not one.hit and url in pages
    ]


def _merged(
    urls: list[str],
    looked: list[CacheLookup],
    live: ExtractResponse | None,
    stored: dict[str, CacheInfo],
    started: float,
) -> ExtractResponse:
    """The pages in the order asked: each hit as the cache served it, each live page with its ``cache`` block."""
    hits = {url: served_page(one) for url, one in zip(urls, looked, strict=True) if one.hit}
    if live is None:
        return ExtractResponse(
            provider=CACHE_PROVIDER,
            documents=[hits[url] for url in urls],
            elapsed_s=round(monotonic() - started, 6),
            cost_usd=0.0,
            cost_source=cast("CostSource", COST_CACHED),
        )
    infos = {url: one.info for url, one in zip(urls, looked, strict=True)}
    pages: dict[str, ExtractedDocument] = {}
    for page in live.documents:
        pages.setdefault(page.url, marked(page, stored.get(page.url) or infos.get(page.url, CacheInfo(status="miss"))))
    ordered = [hits.get(url) or pages.pop(url, None) for url in urls]
    documents = [page for page in ordered if page is not None] + list(pages.values())
    return live.model_copy(update={"documents": documents})


def _store_named(cache: Any, asynchronous: bool, *, allow_redis: bool) -> Any:
    """The store a name builds -- ``"memory"``, a file path, or from the environment a Redis URL -- else None."""
    if not isinstance(cache, str | os.PathLike):
        return None
    from web_router.cache import (
        AsyncMemoryCacheStore,
        AsyncRedisCacheStore,
        AsyncSqliteCacheStore,
        MemoryCacheStore,
        RedisCacheStore,
        SqliteCacheStore,
    )

    text = os.fspath(cache)
    if text == CACHE_ENV_MEMORY:
        return AsyncMemoryCacheStore() if asynchronous else MemoryCacheStore()
    if text.startswith(CACHE_REDIS_SCHEMES):
        if not allow_redis:
            raise ConfigurationError(MSG_CACHE_BAD_ARG.format(value="<a Redis URL>"))
        return AsyncRedisCacheStore(text) if asynchronous else RedisCacheStore(text)
    return AsyncSqliteCacheStore(text) if asynchronous else SqliteCacheStore(text)


def _checked_store(store: Any) -> Any:
    if not all(callable(getattr(store, name, None)) for name in ("get_many", "set", "delete")):
        raise ConfigurationError(MSG_CACHE_BAD_ARG.format(value=type(store).__name__))
    return store


def _mismatch(router: str, store: Any, asynchronous: bool) -> str:
    kind, other = ("an async", "an AsyncCacheStore") if asynchronous else ("a sync", "a CacheStore")
    return MSG_CACHE_SYNC_ASYNC.format(router=router, kind=kind, store=type(store).__name__, other=other)
