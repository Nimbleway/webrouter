"""What a search needs before it runs, on either router: its request and backend, or the data APIs alone."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, NamedTuple, cast

from web_router.client_requests import build_search_request
from web_router.data_api_discovery import load_catalog, matches_only, with_matches
from web_router.providers._auto_index import refuse_index
from web_router.types import SearchResponse

if TYPE_CHECKING:
    from web_router.client import WebRouter
    from web_router.providers.base import SearchProvider
    from web_router.routing import Budget
    from web_router.types import Provider, Recency, ResearchEffort, SearchDepth, SearchIndex, SearchRequest
    from web_router.vendors.catalog import VendorCatalog


class SearchPlan:
    """What both routers share: the data-APIs-only answer, or what a web search needs to run and be matched."""

    def _search_plan(
        self,
        query: str,
        provider: str | Provider | SearchProvider | None,
        max_results: int | None,
        budget: Budget | None,
        options: dict[str, Any],
        matching: Matching,
    ) -> SearchResponse | WebSearch:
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
        return WebSearch(refuse_index(router, provider, request), request, catalog, configured_only)

    def _with_matches(self, response: SearchResponse, plan: WebSearch) -> SearchResponse:
        source = cast("WebRouter", self).vendor_credential_source()
        return with_matches(response, source, catalog=plan.catalog, configured_only=plan.configured_only)


class Matching(NamedTuple):
    """Which data APIs a search lists beside, or instead of, the web results."""

    data_apis: bool
    data_apis_only: bool
    configured_only: bool


@dataclass(frozen=True)
class WebSearch:
    chain: SearchProvider
    request: SearchRequest
    catalog: VendorCatalog | None
    configured_only: bool


def search_options(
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
