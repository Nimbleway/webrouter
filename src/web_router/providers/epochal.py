"""Epochal search provider, over the Live Search API.

Talks to the REST endpoint directly. Install with the ``search`` extra. Reads
``EPOCHAL_API_KEY`` unless a key is passed explicitly. Epochal answers requests
from the United States only, for now; from anywhere else a search raises
``ProviderError`` with Epochal's 403.

Search maps ``max_results``, both domain lists, ``country``, ``locale``,
``recency`` and ``search_depth``. ``categories``, ``published_before`` and the
rest are reachable through ``provider_options``.
"""

from __future__ import annotations

from typing import Any, ClassVar

import httpx

from web_router.constants import ENV_EPOCHAL_API_KEY, PROVIDER_EPOCHAL
from web_router.constants_epochal import (
    EPOCHAL_API_KEY_HEADER,
    EPOCHAL_BASE_URL,
    EPOCHAL_DATE_FORMAT,
    EPOCHAL_DEPTH,
    EPOCHAL_MAX_DOMAINS,
    EPOCHAL_MAX_RESULTS,
    EPOCHAL_REGION_REFUSAL,
    EPOCHAL_SEARCH_NAMES,
    EPOCHAL_SEARCH_PARAMETERS,
    EPOCHAL_SEARCH_PATH,
    MSG_EPOCHAL_DOMAINS,
    MSG_EPOCHAL_NO_RESULTS,
)
from web_router.exceptions import ProviderError
from web_router.providers._clock import recency_start
from web_router.providers._http import HttpSearchProvider
from web_router.providers._search_text import DOMAIN_LISTS, named_result
from web_router.providers._utils import build_payload, mapped
from web_router.types import SearchRequest, SearchResponse
from web_router.types_errors import ERROR_KIND_BAD_REQUEST, ProviderErrorKind


class EpochalProvider(HttpSearchProvider):
    """Routes searches to Epochal Live Search.

    A result's content is the page's text when ``search_depth="deep"`` asked for
    it, and Epochal's snippet otherwise. Epochal ranks its results but returns
    no score.
    """

    name: ClassVar[str] = PROVIDER_EPOCHAL
    supported_parameters: ClassVar[frozenset[str]] = EPOCHAL_SEARCH_PARAMETERS
    refusal_reasons: ClassVar[dict[str, str]] = dict.fromkeys(DOMAIN_LISTS, MSG_EPOCHAL_DOMAINS)

    base_url: ClassVar[str] = EPOCHAL_BASE_URL
    search_path: ClassVar[str] = EPOCHAL_SEARCH_PATH
    env_api_key: ClassVar[str] = ENV_EPOCHAL_API_KEY
    api_key_header: ClassVar[str] = EPOCHAL_API_KEY_HEADER

    @classmethod
    def refused_options(cls, request: SearchRequest) -> dict[str, Any]:
        """Both domain lists when they hold more entries than Epochal takes, or share one."""
        lists = {name: getattr(request, name) or [] for name in DOMAIN_LISTS}
        include, exclude = lists.values()
        if len(include) + len(exclude) <= EPOCHAL_MAX_DOMAINS and not set(include) & set(exclude):
            return {}
        return {name: domains for name, domains in lists.items() if domains}

    def _build_payload(self, request: SearchRequest) -> dict[str, Any]:
        since = recency_start(request.recency)
        return build_payload(
            request,
            EPOCHAL_SEARCH_NAMES,
            query=request.query,
            num_results=min(request.max_results, EPOCHAL_MAX_RESULTS) if request.max_results else None,
            languages=[request.locale.replace("_", "-")] if request.locale else None,
            published_after=since.strftime(EPOCHAL_DATE_FORMAT) if since else None,
            **(mapped(EPOCHAL_DEPTH, request.search_depth) or {}),
        )

    def _to_response(self, request: SearchRequest, payload: dict[str, Any]) -> SearchResponse:
        hits = payload.get("results")
        if not isinstance(hits, list):
            raise ProviderError(self.name, MSG_EPOCHAL_NO_RESULTS.format(fields=", ".join(sorted(payload)) or "none"))
        return SearchResponse(
            provider=self.name,
            query=request.query,
            results=[
                named_result(hit, request.search_depth, snippet="snippet", body="text", date="published_at")
                for hit in hits
                if isinstance(hit, dict) and hit.get("url")
            ],
            request_id=payload.get("request_id"),
            raw=payload,
        )

    def _error_kind(self, exc: httpx.HTTPStatusError) -> ProviderErrorKind | None:
        """``bad_request`` for a caller outside the United States, whose key is not at fault; others by status."""
        refused = exc.response.status_code == httpx.codes.FORBIDDEN and EPOCHAL_REGION_REFUSAL in exc.response.text
        return ERROR_KIND_BAD_REQUEST if refused else None
