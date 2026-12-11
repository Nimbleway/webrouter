"""Tavily extraction, over the Extract API.

:class:`TavilyExtractProvider` fetches page contents from Tavily's REST API
over httpx, re-exported by :mod:`web_router.providers.tavily`; what it shares
with search is in :mod:`web_router.providers.tavily_http`. Reads
``TAVILY_API_KEY`` unless a key is passed explicitly, and can run keyless
against Tavily's anonymous tier -- see ``allow_keyless``. An extract sends the
URLs and ``format``; everything else its API offers is reachable through
``provider_options``.
"""

from __future__ import annotations

from typing import Any, ClassVar

from web_router.constants import (
    PROVIDER_TAVILY,
    TAVILY_EXTRACT_DEFAULT_FORMAT,
    TAVILY_EXTRACT_FORMATS,
    TAVILY_EXTRACT_MIN_TIMEOUT,
    TAVILY_EXTRACT_RESULT_FIELD,
)
from web_router.constants_mode_parts_extract import TAVILY_EXTRACT_TIERS
from web_router.constants_tavily import TAVILY_EXTRACT_PATH, TAVILY_EXTRACT_TIMEOUT
from web_router.providers._cost import keyless_cost
from web_router.providers._http import HttpExtractProvider
from web_router.providers._utils import build_payload
from web_router.providers.tavily_http import TavilyHttp, clamped_timeout
from web_router.types import (
    EXTRACT_FORMAT_ONLY,
    ExtractedDocument,
    ExtractFailure,
    ExtractFormat,
    ExtractRequest,
    ExtractResponse,
)

_MAPPED_DOCUMENT_FIELDS = frozenset({"url", "title", TAVILY_EXTRACT_RESULT_FIELD})


class TavilyExtractProvider(TavilyHttp, HttpExtractProvider):
    """Fetches page contents through the Tavily Extract API.

    Built like :class:`~web_router.providers.tavily.TavilyProvider`; its
    ``timeout`` is seconds per extract. Verified live: the extract endpoint
    answers keyless too, rate-limited.
    """

    name: ClassVar[str] = PROVIDER_TAVILY
    tiers = TAVILY_EXTRACT_TIERS
    supported_parameters: ClassVar[frozenset[str]] = EXTRACT_FORMAT_ONLY
    supported_formats: ClassVar[frozenset[ExtractFormat]] = frozenset(TAVILY_EXTRACT_FORMATS)
    default_format: ClassVar[ExtractFormat] = TAVILY_EXTRACT_DEFAULT_FORMAT
    batches_urls: ClassVar[bool] = True
    extract_path: ClassVar[str] = TAVILY_EXTRACT_PATH
    default_timeout: ClassVar[float] = TAVILY_EXTRACT_TIMEOUT
    timeout_in_body: ClassVar[bool] = True
    list_fields: ClassVar[tuple[str, ...]] = ("results", "failed_results")

    def _call_kwargs(self, request: ExtractRequest, urls: list[str]) -> dict[str, Any]:
        return self._send(self._build_payload(request, urls))

    def _build_payload(self, request: ExtractRequest, urls: list[str]) -> dict[str, Any]:
        """Translate a normalized request into Tavily's extract fields."""
        payload = build_payload(
            request,
            None,
            self,
            urls=urls,
            format=TAVILY_EXTRACT_FORMATS[self.format_of(request)],
            timeout=self._timeout,
        )
        return clamped_timeout(payload, TAVILY_EXTRACT_TIMEOUT, TAVILY_EXTRACT_MIN_TIMEOUT)

    def _to_response(self, request: ExtractRequest, urls: list[str], payload: dict[str, Any]) -> ExtractResponse:
        body_format = self.format_of(request)
        documents = [
            ExtractedDocument(
                url=item.get("url", ""),
                title=item.get("title") or "",
                content=item.get(TAVILY_EXTRACT_RESULT_FIELD) or "",
                format=body_format,
                extra={k: v for k, v in item.items() if k not in _MAPPED_DOCUMENT_FIELDS},
            )
            for item in payload.get("results") or []
        ]

        return ExtractResponse(
            provider=self.name,
            documents=documents,
            # Tavily reports the URLs it could not fetch rather than failing the
            # call, which is the behaviour the base class gives every backend.
            failures=[
                ExtractFailure(url=item.get("url", ""), error=item.get("error") or "")
                for item in payload.get("failed_results") or []
            ],
            request_id=payload.get("request_id"),
            raw=[payload],
            **keyless_cost(self),
        )
