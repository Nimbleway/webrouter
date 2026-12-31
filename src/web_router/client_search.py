"""``search()`` on the routers, kept apart so ``client.py`` stops growing.

:class:`~web_router.WebRouter` and :class:`~web_router.AsyncWebRouter` take these as
mixins, so ``router.search`` is where it always was. Beside the web results it
lists the data APIs whose catalog entries match the query, found locally and
never called (see :mod:`web_router.data_api_discovery`).
"""

from __future__ import annotations

import asyncio
from functools import partial
from typing import TYPE_CHECKING, Any, cast

from typing_extensions import Unpack

from web_router.client_cache import checked_max_age
from web_router.client_caching import AsyncCaching, SyncCaching
from web_router.client_names import WebCallNames, call_names
from web_router.client_requests import with_timeout
from web_router.client_search_plan import Matching, SearchPlan, WebSearch, search_options
from web_router.constants_cache import CACHE_BYPASS_DATA_APIS_ONLY
from web_router.data_api_discovery import warm_catalog
from web_router.types import SearchResponse

if TYPE_CHECKING:
    from web_router.client import AsyncWebRouter, WebRouter
    from web_router.providers.base import SearchProvider
    from web_router.routing import Budget
    from web_router.routing.contract import OptimizeFor
    from web_router.types import Provider, Recency, ResearchEffort, SearchDepth, SearchIndex
    from web_router.types_options import SafeSearch


class SyncSearch(SearchPlan, SyncCaching):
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
        **names: Unpack[WebCallNames[SearchProvider]],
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
        does; running out with no answer, not even an empty one, raises :class:`~web_router.DeadlineExceededError`.

        ``max_age`` is the oldest cached response this call accepts, in seconds, on a router built with
        ``cache=``. A hit calls no vendor and costs nothing. ``0`` goes live, and the response is stored unless it is
        one the cache never stores, such as a search whose ``max_results`` or ``search_depth`` an attached router set.
        An earlier entry then stays, and a later call it can still serve gets it again.
        """
        provider, provider_options, goal = call_names(provider, provider_options, names)
        budget = with_timeout(budget, timeout)
        checked_max_age(max_age)  # here too, since a data_apis_only search never reaches the cache
        options = search_options(
            search_depth, include_domains, exclude_domains, country, locale, recency, effort, index
        )
        options |= {"safe_search": safe_search, "provider_options": provider_options}
        plan = self._search_plan(
            query, provider, max_results, budget, options, Matching(data_apis, data_apis_only, configured_only)
        )
        if isinstance(plan, SearchResponse):
            return self._bypassed(plan, CACHE_BYPASS_DATA_APIS_ONLY)
        return self._searched(plan, budget, max_age, goal)

    def _searched(
        self, plan: WebSearch, budget: Budget | None, max_age: float | None, goal: OptimizeFor | None
    ) -> SearchResponse:
        router = cast("WebRouter", self)
        cached = partial(self._cached, "search", max_age, goal)
        response = router._routed(plan.chain, plan.request, budget, plan.chain.search, goal, cached)
        return self._with_matches(response, plan)


class AsyncSearch(SearchPlan, AsyncCaching):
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
        **names: Unpack[WebCallNames[SearchProvider]],
    ) -> SearchResponse:
        """Search the web through ``provider`` (or the router's default), with the data APIs that match.

        The options are the sync router's; see :meth:`~web_router.WebRouter.search`. Prefer
        ``timeout`` to wrapping the call in :func:`asyncio.wait_for`: it cuts each vendor call off cleanly.
        """
        provider, provider_options, goal = call_names(provider, provider_options, names)
        budget = with_timeout(budget, timeout)
        checked_max_age(max_age)  # here too, since a data_apis_only search never reaches the cache
        await asyncio.to_thread(warm_catalog, data_apis or data_apis_only)  # the first read is file IO
        options = search_options(
            search_depth, include_domains, exclude_domains, country, locale, recency, effort, index
        )
        options |= {"safe_search": safe_search, "provider_options": provider_options}
        plan = self._search_plan(
            query, provider, max_results, budget, options, Matching(data_apis, data_apis_only, configured_only)
        )
        if isinstance(plan, SearchResponse):
            return self._bypassed(plan, CACHE_BYPASS_DATA_APIS_ONLY)
        return await self._searched(plan, budget, max_age, goal)

    async def _searched(
        self, plan: WebSearch, budget: Budget | None, max_age: float | None, goal: OptimizeFor | None
    ) -> SearchResponse:
        router = cast("AsyncWebRouter", self)
        cached = partial(self._acached, "search", max_age, goal)
        response = await router._arouted(plan.chain, plan.request, budget, plan.chain.asearch, goal, cached)
        return self._with_matches(response, plan)
