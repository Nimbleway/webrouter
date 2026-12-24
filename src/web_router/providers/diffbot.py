"""Diffbot search, over the Web Search API.

Talks to the REST endpoint directly: web-router uses a few fields of it,
which an SDK dependency would not simplify. :class:`DiffbotProvider` searches;
:mod:`web_router.providers.diffbot_extract` reads a page and
:mod:`web_router.providers.diffbot_research` runs the search agent. Install
with the ``search`` extra. Reads ``DIFFBOT_API_TOKEN`` unless a key is passed
explicitly.

Slim by design: only ``max_results`` is mapped. Diffbot's query operators
(``site:``, ``after:``, ``before:``) work written into the query.
"""

from __future__ import annotations

import math
from typing import Any, ClassVar

from web_router.constants import ENV_DIFFBOT_API_TOKEN, PROVIDER_DIFFBOT
from web_router.constants_diffbot import (
    DIFFBOT_API_KEY_PREFIX,
    DIFFBOT_LLM_BASE_URL,
    DIFFBOT_SEARCH_NAMES,
    DIFFBOT_SEARCH_PARAMETERS,
    DIFFBOT_SEARCH_PATH,
    DIFFBOT_SEARCH_RESULTS_FIELD,
    MSG_DIFFBOT_NO_RESULTS,
)
from web_router.exceptions import ProviderError
from web_router.providers._http import HttpSearchProvider
from web_router.providers._utils import build_payload, field_names
from web_router.snippet import as_snippet
from web_router.types import SearchRequest, SearchResponse, SearchResult

_MAPPED_RESULT_FIELDS = frozenset({"pageUrl", "title", "content", "score", "date"})


def _finite_score(score: Any) -> float | None:
    """A real number, or ``None``: a boolean, NaN or infinity is not a score to rank by."""
    if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(score):
        return None
    return float(score)


class DiffbotProvider(HttpSearchProvider):
    """Routes searches to the Diffbot Web Search API.

    A result's content is the passage Diffbot spliced out of the page for the
    query, as markdown, and its description is the opening of that. ``score`` is
    Diffbot's 0-to-1 relevance and ``published_date`` its ``date``, as sent
    (RFC 1123), on the results that have one.
    """

    name: ClassVar[str] = PROVIDER_DIFFBOT
    supported_parameters: ClassVar[frozenset[str]] = DIFFBOT_SEARCH_PARAMETERS

    base_url: ClassVar[str] = DIFFBOT_LLM_BASE_URL
    search_path: ClassVar[str] = DIFFBOT_SEARCH_PATH
    env_api_key: ClassVar[str] = ENV_DIFFBOT_API_TOKEN
    api_key_prefix: ClassVar[str] = DIFFBOT_API_KEY_PREFIX

    def _build_payload(self, request: SearchRequest) -> dict[str, Any]:
        return build_payload(request, DIFFBOT_SEARCH_NAMES, text=[request.query])

    def _to_response(self, request: SearchRequest, payload: dict[str, Any]) -> SearchResponse:
        hits = payload.get(DIFFBOT_SEARCH_RESULTS_FIELD)
        if not isinstance(hits, list):
            raise ProviderError(self.name, MSG_DIFFBOT_NO_RESULTS.format(fields=field_names(payload)))
        return SearchResponse(
            provider=self.name,
            query=request.query,
            results=[self._to_result(hit) for hit in hits if hit.get("pageUrl")],
            raw=payload,
        )

    @staticmethod
    def _to_result(hit: dict[str, Any]) -> SearchResult:
        content = hit.get("content") or ""
        return SearchResult(
            url=hit["pageUrl"],
            title=hit.get("title") or "",
            description=as_snippet(content),
            content=content,
            score=_finite_score(hit.get("score")),
            published_date=hit.get("date"),
            extra={k: v for k, v in hit.items() if k not in _MAPPED_RESULT_FIELDS},
        )
