"""The lookup around search, extract and answer, mixed into both routers.

A routed call (:mod:`web_router.routing.routed`) runs through it, and it runs the live part. So whatever wraps a routed
call sees a hit too, which asks no router, reserves no budget and calls no vendor: it is logged at zero cost from the
``cached`` source. The cache itself is :mod:`web_router.client_cache`'s.

A response is not stored when the call's own router set an option of it: other calls that left the option open would
be served that router's choice.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from time import monotonic
from typing import TYPE_CHECKING, Any, TypeVar, cast

from web_router.cache.caller import marked
from web_router.cache.lookup import CacheLookup
from web_router.cache.pages import hits_only, merged_pages, missed_pages, page_params, paired, stored_under
from web_router.cache.served import permitted, permitted_pages, pinned_vendor, request_params, served
from web_router.client_cache import RouterCache, checked_max_age
from web_router.client_names import _goal_keyed
from web_router.constants_cache import CACHE_REASON_GOVERNANCE, CACHE_REASON_STORE_ERROR
from web_router.exceptions import DeadlineExceededError, ProviderError
from web_router.exceptions_budget import BudgetExceededError
from web_router.providers._page_vendors import PageVendors, noting_vendors
from web_router.types import ExtractedDocument, ExtractResponse
from web_router.types_cache_info import CacheInfo

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from web_router.routing.contract import OptimizeFor

_ResponseT = TypeVar("_ResponseT")

_LIVE_FAILED = (ProviderError, DeadlineExceededError, BudgetExceededError)
"""What fetching an extract's misses may raise and still leave the pages the cache held to return."""


class SyncCaching(RouterCache):
    if TYPE_CHECKING:

        def _spent(self, response: Any, method: str) -> Any: ...

    def _cached(
        self,
        tool: str,
        max_age: float | None,
        goal: OptimizeFor | None,
        chain: Any,
        request: Any,
        live: Callable[..., _ResponseT],
    ) -> _ResponseT:
        """What the cache holds, when fresh enough for this call; else the ``live`` response, stored when it may be."""
        checked_max_age(max_age)
        if self._cache is None or self._policed():
            return self._bypassed(live(request), CACHE_REASON_GOVERNANCE)
        started = monotonic()
        requested = getattr(request, "max_results", None)
        keyed = _goal_keyed(request_params(chain, request), goal, chain)
        looked = self._cache.lookup(tool, keyed, max_age=max_age, vendor=pinned_vendor(chain), requested=requested)
        looked = permitted(looked, tool, chain, request)
        hit = _hit(looked, request, started)
        if hit is not None:
            return cast("_ResponseT", self._spent(hit, tool))
        chosen: list[bool] = []  # filled when the call's router sets an option
        response: Any = live(request, lambda: chosen.append(True))
        looked = replace(looked, key=None) if chosen else looked
        return cast("_ResponseT", marked(response, self._cache.store(looked, response, response.provider)))

    def _cached_pages(
        self,
        max_age: float | None,
        goal: OptimizeFor | None,
        chain: Any,
        request: Any,
        live: Callable[[Any], ExtractResponse],
    ) -> ExtractResponse:
        """An extract: each page the cache holds is served from it, and only the rest are fetched live."""
        checked_max_age(max_age)
        if self._cache is None:
            return live(request)
        if self._policed():
            return self._bypassed_pages(live(request), CACHE_REASON_GOVERNANCE)
        started, (pages, resolved) = monotonic(), page_params(chain, request)
        params = [_goal_keyed(page, goal, chain) for page in pages]
        looked = self._cache.lookup_many("extract", params, max_age=max_age, vendor=pinned_vendor(chain))
        looked = permitted_pages(looked, chain, request)
        misses, missed = missed_pages(request, looked)
        try:
            with noting_vendors() as vendors:
                fetched = live(missed) if misses else None
        except _LIVE_FAILED as exc:
            hits = hits_only(request.urls, looked, misses, exc, started)
            if hits is None:
                raise
            return cast("ExtractResponse", self._spent(hits, "extract"))
        pairs = paired(request.urls, misses, fetched)
        stored: dict[int, CacheInfo] = {}
        for index, page in pairs.items():
            if fetched is not None:
                where = stored_under(self._cache, looked, params, index, page, resolved)
                stored[index] = said = self._cache.store(where, page, vendors.of(page, fetched.provider))
                if said.reason == CACHE_REASON_STORE_ERROR:  # asked once: a store that times out would do so per page
                    stored = dict.fromkeys(pairs, said) | stored
                    break
        merged = merged_pages(looked, fetched, pairs, stored, started)
        return self._spent(merged, "extract") if fetched is None else merged


class AsyncCaching(RouterCache):
    _async_cache = True

    if TYPE_CHECKING:

        def _spent(self, response: Any, method: str) -> Any: ...

    async def _acached(
        self,
        tool: str,
        max_age: float | None,
        goal: OptimizeFor | None,
        chain: Any,
        request: Any,
        live: Callable[..., Awaitable[_ResponseT]],
    ) -> _ResponseT:
        """:meth:`SyncCaching._cached` on the async router."""
        checked_max_age(max_age)
        if self._cache is None or self._policed():
            return self._bypassed(await live(request), CACHE_REASON_GOVERNANCE)
        started = monotonic()
        requested = getattr(request, "max_results", None)
        looked = await self._cache.alookup(
            tool,
            _goal_keyed(request_params(chain, request), goal, chain),
            max_age=max_age,
            vendor=pinned_vendor(chain),
            requested=requested,
        )
        looked = permitted(looked, tool, chain, request)
        hit = _hit(looked, request, started)
        if hit is not None:
            return cast("_ResponseT", self._spent(hit, tool))
        chosen: list[bool] = []  # filled when the call's router sets an option
        response: Any = await live(request, lambda: chosen.append(True))
        looked = replace(looked, key=None) if chosen else looked
        return cast("_ResponseT", marked(response, await self._cache.astore(looked, response, response.provider)))

    async def _acached_pages(
        self,
        max_age: float | None,
        goal: OptimizeFor | None,
        chain: Any,
        request: Any,
        live: Callable[[Any], Awaitable[ExtractResponse]],
    ) -> ExtractResponse:
        """:meth:`SyncCaching._cached_pages` on the async router."""
        checked_max_age(max_age)
        if self._cache is None:
            return await live(request)
        if self._policed():
            return self._bypassed_pages(await live(request), CACHE_REASON_GOVERNANCE)
        started, (pages, resolved) = monotonic(), page_params(chain, request)
        params = [_goal_keyed(page, goal, chain) for page in pages]
        looked = await self._cache.alookup_many("extract", params, max_age=max_age, vendor=pinned_vendor(chain))
        looked = permitted_pages(looked, chain, request)
        misses, missed = missed_pages(request, looked)
        try:
            with noting_vendors() as vendors:
                fetched = await live(missed) if misses else None
        except _LIVE_FAILED as exc:
            hits = hits_only(request.urls, looked, misses, exc, started)
            if hits is None:
                raise
            return cast("ExtractResponse", self._spent(hits, "extract"))
        pairs = paired(request.urls, misses, fetched)
        stored: dict[int, CacheInfo] = {}
        under: dict[str | None, list[tuple[int, CacheLookup, ExtractedDocument]]] = {}
        for index, page in pairs.items():
            where = stored_under(self._cache, looked, params, index, page, resolved)
            under.setdefault(where.key, []).append((index, where, page))
        await asyncio.gather(*(self._astore_in_order(stored, same, vendors, fetched) for same in under.values()))
        merged = merged_pages(looked, fetched, pairs, stored, started)
        return self._spent(merged, "extract") if fetched is None else merged

    async def _astore_in_order(
        self,
        stored: dict[int, CacheInfo],
        pages: list[tuple[int, CacheLookup, ExtractedDocument]],
        vendors: PageVendors,
        fetched: ExtractResponse | None,
    ) -> None:
        """Store ``pages``, all under one key, one after another, so the last is what stays, as on the sync router."""
        for index, where, page in pages:
            if self._cache is not None and fetched is not None:
                stored[index] = said = await self._cache.astore(where, page, vendors.of(page, fetched.provider))
                if said.reason == CACHE_REASON_STORE_ERROR:  # asked once, as on the sync router
                    stored.update((left, said) for left, _, _ in pages if left not in stored)
                    break


def _hit(looked: CacheLookup, request: Any, started: float) -> Any:
    return served(looked, request, round(monotonic() - started, 6)) if looked.hit else None
