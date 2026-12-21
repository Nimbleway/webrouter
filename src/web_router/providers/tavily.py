"""Tavily providers, calling its REST API over httpx.

Search and extract are separate classes, each over its own endpoint; what they
share is in :mod:`web_router.providers.tavily_http`. Both read
``TAVILY_API_KEY`` unless a key is passed explicitly, and both can run keyless
against Tavily's anonymous tier -- see ``allow_keyless``.
:class:`TavilyExtractProvider` lives in :mod:`web_router.providers.tavily_extract`
and is re-exported here.

Search maps every shared option but ``effort``: Tavily's latency tiers share
the ``search_depth`` field our depth uses. ``country`` reaches the country names
Tavily lists, ``locale`` a strict language filter and ``recency`` a time range
that drops undated pages. An extract sends the URLs and ``format``. Everything
else its API offers is reachable through ``provider_options``.
"""

from __future__ import annotations

from typing import Any, ClassVar

from web_router.constants import PROVIDER_TAVILY, TAVILY_PARAMS_BY_DEPTH
from web_router.constants_mode_parts import TAVILY_TIERS
from web_router.constants_tavily import (
    MSG_TAVILY_COUNTRY,
    TAVILY_COUNTRIES,
    TAVILY_GENERAL_TOPIC,
    TAVILY_LANGUAGE_FILTER,
    TAVILY_PARAM_NAMES,
    TAVILY_RECENCY_FILTER,
    TAVILY_SEARCH_PARAMETERS,
    TAVILY_SEARCH_PATH,
    TAVILY_SEARCH_TIMEOUT,
    TAVILY_SEARCH_TIMEOUT_CAP,
    TAVILY_TIME_RANGE,
)
from web_router.providers._cost import keyless_cost
from web_router.providers._http import HttpSearchProvider
from web_router.providers._index import IndexedSearchProvider, index_fields
from web_router.providers._language import language_code
from web_router.providers._safe_search import safe_search_fields
from web_router.providers._search_text import lite_body
from web_router.providers._utils import best_text, build_payload, mapped
from web_router.providers.tavily_extract import TavilyExtractProvider as TavilyExtractProvider
from web_router.providers.tavily_http import TavilyHttp, clamped_timeout
from web_router.snippet import as_snippet
from web_router.types import (
    SearchRequest,
    SearchResponse,
    SearchResult,
)

_MAPPED_RESULT_FIELDS = frozenset({"url", "title", "content", "raw_content", "score", "published_date"})


def search_fields(
    request: SearchRequest, *, timeout: float | None = None, modes: Any = None, route: str = PROVIDER_TAVILY
) -> dict[str, Any]:
    """Tavily's search fields for ``request``: its REST body's fields, and the call's ``timeout``; ``safe_search``
    only where ``route`` maps it."""
    depth = mapped(TAVILY_PARAMS_BY_DEPTH, request.search_depth)
    return build_payload(
        request,
        TAVILY_PARAM_NAMES,
        modes,
        query=request.query,
        timeout=timeout,
        country=TAVILY_COUNTRIES[request.country.upper()] if request.country else None,
        # The language alone, as the ISO 639-1 code Tavily documents.
        language=language_code(request.locale) if request.locale else None,
        time_range=mapped(TAVILY_TIME_RANGE, request.recency),
        **(depth or {}),
        **index_fields(PROVIDER_TAVILY, request),
        **(TAVILY_LANGUAGE_FILTER if request.locale else {}),
        **(TAVILY_RECENCY_FILTER if request.recency else {}),
        **safe_search_fields(route, request),
    )


class TavilyProvider(TavilyHttp, IndexedSearchProvider, HttpSearchProvider):
    """Routes searches to the Tavily Search API.

    Built with ``api_key`` (else ``TAVILY_API_KEY``), ``api_base_url``,
    ``timeout`` -- seconds per search, as Tavily takes it per call -- and
    ``allow_keyless``: run on Tavily's rate-limited anonymous tier when no key
    is available. Off by default: a missing key on a provider the caller named
    should say so, not quietly downgrade the account it searches under. Other
    keywords go to the ``httpx`` clients, as on every HTTP backend.
    """

    name: ClassVar[str] = PROVIDER_TAVILY
    tiers = TAVILY_TIERS
    supported_parameters: ClassVar[frozenset[str]] = TAVILY_SEARCH_PARAMETERS | {"index"}
    refusal_reasons: ClassVar[dict[str, str]] = {"country": MSG_TAVILY_COUNTRY}
    search_path: ClassVar[str] = TAVILY_SEARCH_PATH
    default_timeout: ClassVar[float] = TAVILY_SEARCH_TIMEOUT
    timeout_cap: ClassVar[float | None] = TAVILY_SEARCH_TIMEOUT_CAP

    def _call_kwargs(self, request: SearchRequest) -> dict[str, Any]:
        return self._send(self._build_payload(request))

    @classmethod
    def refused_options(cls, request: SearchRequest) -> dict[str, Any]:
        """A ``country`` Tavily does not list, or one asked for on a topic other than general."""
        topic = request.provider_options.get("topic", TAVILY_GENERAL_TOPIC)
        if request.country and (request.country.upper() not in TAVILY_COUNTRIES or topic != TAVILY_GENERAL_TOPIC):
            return {"country": request.country}
        return {}

    def _build_payload(self, request: SearchRequest) -> dict[str, Any]:
        """Translate a normalized request into Tavily's search fields."""
        return clamped_timeout(search_fields(request, timeout=self._timeout, modes=self), TAVILY_SEARCH_TIMEOUT)

    def _to_response(self, request: SearchRequest, payload: object) -> SearchResponse:
        raw = payload if isinstance(payload, dict) else None
        rows = raw.get("results") if raw is not None else None
        results = []
        for item in rows if isinstance(rows, list) else ():
            if not isinstance(item, dict):
                continue
            # Tavily's `content` is the matched snippet, up to three chunks at
            # `basic`; the full page, when asked for, arrives as `raw_content`.
            snippet = item.get("content") or ""
            results.append(
                SearchResult(
                    url=item.get("url") or "",
                    title=item.get("title") or "",
                    description=as_snippet(snippet),
                    content=lite_body(best_text(item.get("raw_content"), snippet), request.search_depth),
                    score=item.get("score"),
                    published_date=item.get("published_date"),
                    extra={k: v for k, v in item.items() if k not in _MAPPED_RESULT_FIELDS},
                )
            )

        return SearchResponse(
            provider=self.name,
            query=request.query,
            results=results,
            answer=raw.get("answer") if raw is not None else None,
            request_id=raw.get("request_id") if raw is not None else None,
            raw=raw,
            **keyless_cost(self),
        )
