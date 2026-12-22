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
import os
from time import monotonic
from typing import TYPE_CHECKING, Any, Final, TypeVar, cast

from web_router._environment import env_value
from web_router.cache.cache import Cache, CacheLookup
from web_router.cache.caller import marked
from web_router.cache.key_specs import normalized_url
from web_router.cache.rules import seconds
from web_router.cache.served import pinned_vendor, request_params, served, served_page
from web_router.constants_cache import (
    CACHE_ENV,
    CACHE_ENV_MEMORY,
    CACHE_PROVIDER,
    CACHE_REASON_UNMATCHED,
    CACHE_REDIS_SCHEMES,
    CACHE_REDIS_URL_SHOWN,
    MSG_CACHE_BAD_ARG,
    MSG_CACHE_NOT_OPENED,
    MSG_CACHE_WANTS_ASYNC,
    MSG_CACHE_WANTS_SYNC,
)
from web_router.constants_cost import COST_CACHED
from web_router.exceptions import ConfigurationError, DeadlineExceededError, ProviderError
from web_router.exceptions_budget import BudgetExceededError
from web_router.exceptions_typed import InvalidParameterError
from web_router.providers._page_vendors import PageVendors, noting_vendors
from web_router.types import ExtractedDocument, ExtractFailure, ExtractResponse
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


_LIVE_FAILED = (ProviderError, DeadlineExceededError, BudgetExceededError)
"""What fetching an extract's misses may raise and still leave the pages the cache held to return."""

FROM_ENVIRONMENT: Final = _FromEnvironment()
"""``cache=``'s default: the cache ``WEB_ROUTER_CACHE`` names, when the router reads the environment; else none."""


class RouterCache:
    """The cache a router was built with, shared by both routers."""

    _cache: Cache | None
    _cache_owned: bool
    _async_cache = False

    @property
    def cache(self) -> Cache | None:
        """The cache this router looks up before it calls a vendor, or None when it has none."""
        return self._cache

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
        built = _opened(cache, asynchronous, allow_redis=bool(named))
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
        started, (params, resolved) = monotonic(), _page_params(chain, request)
        looked = self._cache.lookup_many("extract", params, max_age=max_age, vendor=pinned_vendor(chain))
        misses = [index for index, one in enumerate(looked) if not one.hit]
        missed = request.model_copy(update={"urls": [request.urls[i] for i in misses]})
        try:
            with noting_vendors() as vendors:
                live = run(missed) if misses else None
        except _LIVE_FAILED as exc:
            if len(misses) == len(looked):
                raise
            return cast(
                "ExtractResponse", self._spent(_hits_only(request.urls, looked, misses, exc, started), "extract")
            )
        pairs = _paired(request.urls, misses, live)
        stored = {
            index: self._cache.store(
                _under(self._cache, looked, params, index, page, resolved), page, vendors.of(page, live.provider)
            )
            for index, page in pairs.items()
            if live is not None
        }
        merged = _merged(request.urls, looked, live, pairs, stored, started)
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
        started, (params, resolved) = monotonic(), _page_params(chain, request)
        looked = await self._cache.alookup_many("extract", params, max_age=max_age, vendor=pinned_vendor(chain))
        misses = [index for index, one in enumerate(looked) if not one.hit]
        missed = request.model_copy(update={"urls": [request.urls[i] for i in misses]})
        try:
            with noting_vendors() as vendors:
                live = await run(missed) if misses else None
        except _LIVE_FAILED as exc:
            if len(misses) == len(looked):
                raise
            return cast(
                "ExtractResponse", self._spent(_hits_only(request.urls, looked, misses, exc, started), "extract")
            )
        pairs = _paired(request.urls, misses, live)
        stored: dict[int, CacheInfo] = {}
        under: dict[str | None, list[tuple[int, CacheLookup, ExtractedDocument]]] = {}
        for index, page in pairs.items():
            where = _under(self._cache, looked, params, index, page, resolved)
            under.setdefault(where.key, []).append((index, where, page))
        await asyncio.gather(*(self._astore_in_order(stored, same, vendors, live) for same in under.values()))
        merged = _merged(request.urls, looked, live, pairs, stored, started)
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


def _page_params(chain: Any, request: Any) -> tuple[list[dict[str, Any]], str]:
    """One set of params per URL, keyed under the format the backend returns when the call names none."""
    params = request_params(chain, request)
    params.pop("urls")
    params["format"] = resolved = chain.format_of(request)
    return [{**params, "url": url} for url in request.urls], resolved


def _under(
    cache: Cache,
    looked: list[CacheLookup],
    params: list[dict[str, Any]],
    index: int,
    page: ExtractedDocument,
    resolved: str,
) -> CacheLookup:
    """Where a live page is stored: under the format it came back in, which is the one asked for but need not be."""
    if page.format is None or page.format == resolved:
        return looked[index]
    return cache.keyed("extract", {**params[index], "format": page.format}, vendor=looked[index].vendor)


def _paired(urls: list[str], misses: list[int], live: ExtractResponse | None) -> dict[int, ExtractedDocument]:
    """Each live page with the position of the URL it was fetched for.

    A vendor may give a page back under its own spelling of the URL (``https://example.com/`` for
    ``https://example.com``), so a page is matched as sent, then as the key spells it, then, when one URL was
    left and one page came back, to that URL. A page matched to none is returned and never stored.
    """
    if live is None:
        return {}
    pages = list(live.documents)
    pairs: dict[int, ExtractedDocument] = {}
    for spelled in (str, _as_keyed):  # as sent, then as the key spells it
        for index in misses:
            if index in pairs:
                continue
            want = spelled(urls[index])
            match = next((page for page in pages if want is not None and spelled(page.url) == want), None)
            if match is not None:
                pairs[index] = match
                pages.remove(match)
    left = [index for index in misses if index not in pairs]
    if len(left) == 1 and len(pages) == 1:
        pairs[left[0]] = pages[0]
    return pairs


def _as_keyed(url: str) -> str | None:
    try:
        return normalized_url(url)
    except ValueError:
        return None


def _merged(
    urls: list[str],
    looked: list[CacheLookup],
    live: ExtractResponse | None,
    pairs: dict[int, ExtractedDocument],
    stored: dict[int, CacheInfo],
    started: float,
) -> ExtractResponse:
    """The pages in the order asked, a repeated URL as often as asked: each hit as the cache served it, each live
    page with its ``cache`` block, and any live page matched to no URL after them."""
    if live is None:
        return _all_hits([served_page(one) for one in looked], [], started)
    documents = [
        served_page(one) if one.hit else marked(pairs[index], stored.get(index) or one.info)
        for index, one in enumerate(looked)
        if one.hit or index in pairs
    ]
    claimed = {id(page) for page in pairs.values()}
    unmatched = CacheInfo(status="miss", reason=CACHE_REASON_UNMATCHED)
    documents += [marked(page, unmatched) for page in live.documents if id(page) not in claimed]
    return live.model_copy(update={"documents": documents})


def _hits_only(
    urls: list[str], looked: list[CacheLookup], misses: list[int], exc: Exception, started: float
) -> ExtractResponse:
    """The pages the cache held, when fetching the rest failed: each of those a failure, as a live call reports it."""
    known = {failure.url: failure for failure in getattr(exc, "url_failures", ())}
    failures = [known.get(url) or ExtractFailure.from_error(url, exc) for url in (urls[index] for index in misses)]
    return _all_hits([served_page(one) for one in looked if one.hit], failures, started)


def _all_hits(documents: list[ExtractedDocument], failures: list[ExtractFailure], started: float) -> ExtractResponse:
    return ExtractResponse(
        provider=CACHE_PROVIDER,
        documents=documents,
        failures=failures,
        elapsed_s=round(monotonic() - started, 6),
        cost_usd=0.0,
        cost_source=cast("CostSource", COST_CACHED),
    )


def checked_max_age(max_age: float | None) -> None:
    """Refuse a ``max_age`` that is not a number of seconds, cache or none, as ``timeout`` is refused."""
    try:
        if max_age is not None:
            seconds(max_age, allow_zero=True)
    except ValueError as exc:
        raise InvalidParameterError("max_age", str(exc)) from None


def _opened(cache: Any, asynchronous: bool, *, allow_redis: bool) -> Any:
    """:func:`_store_named`'s store; one that cannot be opened (no such folder, not a database, a bad URL) is refused.

    A name that is a URL may hold a password, and the error it raised may quote it: only the error's type is shown.
    """
    import sqlite3

    try:
        return _store_named(cache, asynchronous, allow_redis=allow_redis)
    except (OSError, ValueError, sqlite3.Error) as exc:
        url = "://" in str(cache)
        error = type(exc).__name__ if url else f"{type(exc).__name__}: {exc}"
        source = CACHE_ENV if allow_redis else "cache="
        raise ConfigurationError(MSG_CACHE_NOT_OPENED.format(source=source, error=error)) from (None if url else exc)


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
            raise ConfigurationError(MSG_CACHE_BAD_ARG.format(value=CACHE_REDIS_URL_SHOWN))
        return AsyncRedisCacheStore(text) if asynchronous else RedisCacheStore(text)
    return AsyncSqliteCacheStore(text) if asynchronous else SqliteCacheStore(text)


def _checked_store(store: Any) -> Any:
    if not all(callable(getattr(store, name, None)) for name in ("get_many", "set", "delete")):
        raise ConfigurationError(MSG_CACHE_BAD_ARG.format(value=type(store).__name__))
    return store


def _mismatch(router: str, store: Any, asynchronous: bool) -> str:
    message = MSG_CACHE_WANTS_ASYNC if asynchronous else MSG_CACHE_WANTS_SYNC
    return message.format(router=router, store=type(store).__name__)
