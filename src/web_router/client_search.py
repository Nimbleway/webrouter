"""``search()`` on the routers, kept apart so ``client.py`` stops growing.

:class:`~web_router.WebRouter` and :class:`~web_router.AsyncWebRouter` take these as
mixins, so ``router.search`` is where it always was. Beside the web results it
lists the data APIs whose catalog entries match the query, found locally and
never called (see :mod:`web_router.data_api_discovery`).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, NamedTuple, cast

from web_router.client_cache import AsyncCaching, SyncCaching, checked_max_age
from web_router.client_requests import build_search_request, with_timeout
from web_router.constants_cache import CACHE_BYPASS_DATA_APIS_ONLY
from web_router.data_api_discovery import load_catalog, matches_only, warm_catalog, with_matches
from web_router.providers._auto_index import refuse_index
from web_router.types import SearchResponse

if TYPE_CHECKING:
    from web_router.client import AsyncWebRouter, WebRouter
    from web_router.providers.base import SearchProvider
    from web_router.routing import Budget
    from web_router.types import Provider, Recency, ResearchEffort, SearchDepth, SearchIndex, SearchRequest
    from web_router.types_options import SafeSearch
    from web_router.vendors.catalog import VendorCatalog


class _SearchPlan:
    """What both routers share: the data-APIs-only answer, or what a web search needs to run and be matched."""

    def _search_plan(
        self,
        query: str,
        provider: str | Provider | SearchProvider | None,
        max_results: int | None,
        budget: Budget | None,
        options: dict[str, Any],
        matching: _Matching,
    ) -> SearchResponse | _WebSearch:
        router = cast("WebRouter", self)
        data_apis, configured_only = matching.data_apis, matching.configured_only
        if matching.data_apis_only:
            return matches_only(
                query,
                router.vendor_credential_source(),
                data_apis=data_apis,
                configured_only=configured_only,
                max_results=max_results,
                web_options={**options, "provider": provider, "budget": budget},
            )
        # The catalog is read before the backend is called, so a broken one is known before anything is billed.
        catalog = load_catalog(data_apis)
        request = build_search_request(query, max_results=max_results, **options)
        return _WebSearch(refuse_index(router, provider, request), request, catalog, configured_only)

    def _with_matches(self, response: SearchResponse, plan: _WebSearch) -> SearchResponse:
        source = cast("WebRouter", self).vendor_credential_source()
        return with_matches(response, source, catalog=plan.catalog, configured_only=plan.configured_only)


class _Matching(NamedTuple):
    """Which data APIs a search lists beside, or instead of, the web results."""

    data_apis: bool
    data_apis_only: bool
    configured_only: bool


@dataclass(frozen=True)
class _WebSearch:
    chain: SearchProvider
    request: SearchRequest
    catalog: VendorCatalog | None
    configured_only: bool


class SyncSearch(_SearchPlan, SyncCaching):
    def search(
        self,
        query: str,
        *,
        provider: str | Provider | SearchProvider | None = None,
        max_results: int | None = None,
        search_depth: SearchDepth | None = None,
        include_domains: list[str] | None = None,
        exclude_domains: list[str] | None = None,
        country: str | None = None,
        locale: str | None = None,
        recency: Recency | None = None,
        effort: ResearchEffort | None = None,
        index: SearchIndex | None = None,
        safe_search: SafeSearch | None = None,
        provider_options: dict[str, Any] | None = None,
        timeout: float | None = None,
        budget: Budget | None = None,
        data_apis: bool = True,
        data_apis_only: bool = False,
        configured_only: bool = False,
        max_age: float | None = None,
    ) -> SearchResponse:
        """Search the web through ``provider`` (or the router's default).

        ``data_apis`` (on by default) also lists, in
        :attr:`~web_router.SearchResponse.data_apis`, the catalog endpoints
        whose words match the query -- found locally, at no cost, and never
        called: run one with :meth:`call_data_api`. ``configured_only`` keeps
        the ones this router holds credentials for. ``data_apis_only`` lists
        them alone and calls no web backend, so it refuses every web option
        but ``max_results``, which then caps the matches.

        ``index`` searches a vertical index -- companies, people, news -- instead of the general web; see
        https://docs.webrouter.net/search#vertical-indexes.

        ``timeout`` caps the seconds the call waits, as ``Budget(time_limit_s=...)``
        does; running out raises :class:`~web_router.DeadlineExceededError`.

        ``max_age`` is the oldest cached response this call accepts, in seconds, on a router built with
        ``cache=``; ``0`` goes live and still stores the response. A hit calls no vendor and costs nothing.
        """
        budget = with_timeout(budget, timeout)
        checked_max_age(max_age)  # here too, since a data_apis_only search never reaches the cache
        options = _options(search_depth, include_domains, exclude_domains, country, locale, recency, effort, index)
        options |= {"safe_search": safe_search, "provider_options": provider_options}
        plan = self._search_plan(
            query, provider, max_results, budget, options, _Matching(data_apis, data_apis_only, configured_only)
        )
        if isinstance(plan, SearchResponse):
            return self._bypassed(plan, CACHE_BYPASS_DATA_APIS_ONLY)
        router = cast("WebRouter", self)
        response = self._cached(
            "search",
            plan.chain,
            plan.request,
            max_age,
            lambda: router._routed(plan.chain, plan.request, budget, plan.chain.search),
        )
        return self._with_matches(response, plan)


class AsyncSearch(_SearchPlan, AsyncCaching):
    async def search(
        self,
        query: str,
        *,
        provider: str | Provider | SearchProvider | None = None,
        max_results: int | None = None,
        search_depth: SearchDepth | None = None,
        include_domains: list[str] | None = None,
        exclude_domains: list[str] | None = None,
        country: str | None = None,
        locale: str | None = None,
        recency: Recency | None = None,
        effort: ResearchEffort | None = None,
        index: SearchIndex | None = None,
        safe_search: SafeSearch | None = None,
        provider_options: dict[str, Any] | None = None,
        timeout: float | None = None,
        budget: Budget | None = None,
        data_apis: bool = True,
        data_apis_only: bool = False,
        configured_only: bool = False,
        max_age: float | None = None,
    ) -> SearchResponse:
        """Search the web through ``provider`` (or the router's default), with the data APIs that match.

        The options are the sync router's; see :meth:`~web_router.WebRouter.search`. Prefer
        ``timeout`` to wrapping the call in :func:`asyncio.wait_for`: it cuts each vendor call off cleanly.
        """
        budget = with_timeout(budget, timeout)
        checked_max_age(max_age)  # here too, since a data_apis_only search never reaches the cache
        await asyncio.to_thread(warm_catalog, data_apis or data_apis_only)  # the first read is file IO
        options = _options(search_depth, include_domains, exclude_domains, country, locale, recency, effort, index)
        options |= {"safe_search": safe_search, "provider_options": provider_options}
        plan = self._search_plan(
            query, provider, max_results, budget, options, _Matching(data_apis, data_apis_only, configured_only)
        )
        if isinstance(plan, SearchResponse):
            return self._bypassed(plan, CACHE_BYPASS_DATA_APIS_ONLY)
        router = cast("AsyncWebRouter", self)
        response = await self._acached(
            "search",
            plan.chain,
            plan.request,
            max_age,
            lambda: router._arouted(plan.chain, plan.request, budget, plan.chain.asearch),
        )
        return self._with_matches(response, plan)


def _options(
    search_depth: SearchDepth | None,
    include_domains: list[str] | None,
    exclude_domains: list[str] | None,
    country: str | None,
    locale: str | None,
    recency: Recency | None,
    effort: ResearchEffort | None,
    index: SearchIndex | None,
) -> dict[str, Any]:
    return {
        "search_depth": search_depth,
        "include_domains": include_domains,
        "exclude_domains": exclude_domains,
        "country": country,
        "locale": locale,
        "recency": recency,
        "effort": effort,
        "index": index,
    }
