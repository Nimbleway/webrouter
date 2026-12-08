"""Desearch SERP results over the Web Search API."""

from __future__ import annotations

from typing import Any, ClassVar, Literal

from web_router.constants import ENV_DESEARCH_API_KEY, PROVIDER_DESEARCH
from web_router.constants_desearch import (
    DESEARCH_BASE_URL,
    DESEARCH_SEARCH_PATH,
    MSG_DESEARCH_FAILED,
    MSG_DESEARCH_HTTP_FAILED,
)
from web_router.exceptions import ProviderError
from web_router.providers._cost import stated_cost
from web_router.providers._http import HttpSearchProvider
from web_router.providers._utils import build_payload
from web_router.snippet import as_snippet
from web_router.types import SearchRequest, SearchResponse, SearchResult
from web_router.types_errors import ERROR_KIND_TIMEOUT, classify

_MAPPED_RESULT_FIELDS = frozenset({"link", "title", "snippet"})


class DesearchProvider(HttpSearchProvider):
    """Searches one Desearch results page with ``DESEARCH_API_KEY``."""

    name: ClassVar[str] = PROVIDER_DESEARCH
    supported_parameters: ClassVar[frozenset[str]] = frozenset({"max_results"})
    base_url: ClassVar[str] = DESEARCH_BASE_URL
    search_path: ClassVar[str] = DESEARCH_SEARCH_PATH
    env_api_key: ClassVar[str] = ENV_DESEARCH_API_KEY
    http_method: ClassVar[Literal["GET", "POST"]] = "GET"

    def _build_payload(self, request: SearchRequest) -> dict[str, Any]:
        return build_payload(request, query=request.query)

    def _to_response(self, request: SearchRequest, payload: dict[str, Any]) -> SearchResponse:
        hits = payload.get("data")
        if not isinstance(hits, list):
            raise ValueError(MSG_DESEARCH_FAILED)
        # The API fixes the page size. Keep the full page in raw so callers can advance start by its actual length.
        return SearchResponse(
            provider=self.name,
            query=request.query,
            results=[self._result(hit) for hit in hits[: request.max_results]],
            raw=payload,
            **stated_cost(payload, "cost_usd"),
        )

    @staticmethod
    def _result(hit: dict[str, Any]) -> SearchResult:
        snippet = hit["snippet"]
        return SearchResult(
            url=hit["link"],
            title=hit["title"],
            description=as_snippet(snippet),
            content=snippet,
            extra={key: value for key, value in hit.items() if key not in _MAPPED_RESULT_FIELDS},
        )

    def _search(self, request: SearchRequest) -> SearchResponse:
        try:
            return super()._search(request)
        except Exception as exc:
            error = self._safe_error(exc)
        # Raise outside the handler so the upstream body or transport error is absent from the exception chain.
        raise error

    async def _asearch(self, request: SearchRequest) -> SearchResponse:
        try:
            return await super()._asearch(request)
        except Exception as exc:
            error = self._safe_error(exc)
        raise error

    def _safe_error(self, exc: Exception) -> ProviderError:
        facts = classify(exc)
        transport_timeout = facts.kind == ERROR_KIND_TIMEOUT and facts.status_code is None
        original = TimeoutError(MSG_DESEARCH_FAILED) if transport_timeout else None
        message = (
            MSG_DESEARCH_HTTP_FAILED.format(status=facts.status_code)
            if facts.status_code is not None
            else MSG_DESEARCH_FAILED
        )
        error = ProviderError(self.name, message, original=original, kind=facts.kind)
        error.status_code = facts.status_code
        error.retry_after = facts.retry_after
        return error
