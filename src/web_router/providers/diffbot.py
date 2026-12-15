"""Diffbot providers, over the Web Search API, the Extract (Analyze) API and the search agent.

Talks to the REST endpoints directly: web-router uses a few fields of each,
which an SDK dependency would not simplify. :class:`DiffbotProvider` searches,
:class:`DiffbotExtractProvider` reads a page and :class:`DiffbotResearchProvider`
runs the search agent. Install with the ``search``, ``extract`` or ``research``
extra. All read ``DIFFBOT_API_TOKEN`` unless a key is passed explicitly.

Slim by design: search maps ``max_results``, extract ``format``, research
nothing. Diffbot's query operators (``site:``, ``after:``, ``before:``) work
written into the query, and Analyze's other parameters are reachable through
``provider_options``.
"""

from __future__ import annotations

import contextlib
import json
import logging
import math
import re
from typing import Any, ClassVar

import httpx

from web_router.constants import ENV_DIFFBOT_API_TOKEN, MSG_EXTRACT_UNSUCCESSFUL, PROVIDER_DIFFBOT
from web_router.constants_diffbot import (
    DIFFBOT_API_KEY_PREFIX,
    DIFFBOT_EXTRACT_BASE_URL,
    DIFFBOT_EXTRACT_DEFAULT_FORMAT,
    DIFFBOT_EXTRACT_FIXED,
    DIFFBOT_EXTRACT_FORMATS,
    DIFFBOT_EXTRACT_MASK,
    DIFFBOT_EXTRACT_PATH,
    DIFFBOT_EXTRACT_RESULT_FIELDS,
    DIFFBOT_EXTRACT_TOKEN_PARAM,
    DIFFBOT_LLM_BASE_URL,
    DIFFBOT_RESEARCH_MODEL,
    DIFFBOT_RESEARCH_PATH,
    DIFFBOT_RESEARCH_TRUNCATED,
    DIFFBOT_SEARCH_NAMES,
    DIFFBOT_SEARCH_PARAMETERS,
    DIFFBOT_SEARCH_PATH,
    DIFFBOT_SEARCH_RESULTS_FIELD,
    MSG_DIFFBOT_NO_RESULTS,
    MSG_DIFFBOT_NO_TEXT,
    MSG_DIFFBOT_RESEARCH_CUT,
    MSG_DIFFBOT_RESEARCH_ERROR,
)
from web_router.exceptions import ProviderError
from web_router.providers._http import HttpExtractProvider, HttpResearchProvider, HttpSearchProvider
from web_router.providers._sse import data_lines
from web_router.providers._utils import build_payload, field_names
from web_router.snippet import as_snippet
from web_router.types import (
    EXTRACT_FORMAT_ONLY,
    Citation,
    ExtractedDocument,
    ExtractFailure,
    ExtractFormat,
    ExtractRequest,
    ExtractResponse,
    ResearchProgress,
    ResearchRequest,
    ResearchResponse,
    SearchRequest,
    SearchResponse,
    SearchResult,
)

_MAPPED_RESULT_FIELDS = frozenset({"pageUrl", "title", "content", "score", "date"})
_MAPPED_OBJECT_FIELDS = frozenset({"pageUrl", "title", *DIFFBOT_EXTRACT_RESULT_FIELDS.values()})

# The heading of the agent's closing source list, `**Sources**`; citations are read from below the last one only.
_SOURCES_HEADING = re.compile(r"^(?:#+ *|\*\*)Sources\b.*$", re.MULTILINE)
# One entry of that list: `1. **[Title](https://url)** · site`, its note on the next line.
_SOURCE = re.compile(r"^(\d+)\. \*\*\[(.*)\]\((\S+)\)\*\*.*\n?(?:[ \t]+(\S.*))?", re.MULTILINE)


def _masked(url: httpx.URL) -> httpx.URL:
    """``url`` with the token's value hidden, for anything that prints or keeps a request's URL."""
    if DIFFBOT_EXTRACT_TOKEN_PARAM not in url.params:
        return url
    return url.copy_set_param(DIFFBOT_EXTRACT_TOKEN_PARAM, DIFFBOT_EXTRACT_MASK)


def _mask_request(exc: httpx.RequestError) -> None:
    # `.request` raises when httpx attached none.
    with contextlib.suppress(RuntimeError):
        exc.request.url = _masked(exc.request.url)


class _MaskToken(logging.Filter):
    """Hides the token in the request URL httpx logs."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(_masked(arg) if isinstance(arg, httpx.URL) else arg for arg in record.args)
        return True


_MASK_TOKEN = _MaskToken()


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


class DiffbotExtractProvider(HttpExtractProvider):
    """Fetches page contents through Diffbot's Analyze API, one URL a call.

    ``markdown`` is Analyze's ``mode=llm``, the whole page. ``text`` is the
    plain text of the page as Analyze classified it, which only some types
    carry -- an article does, a list page does not -- so a page without one is
    a failure naming its type rather than an empty document.

    Analyze takes the token as a query parameter and refuses it as a header, so
    it travels in the URL.
    """

    name: ClassVar[str] = PROVIDER_DIFFBOT
    supported_parameters: ClassVar[frozenset[str]] = EXTRACT_FORMAT_ONLY
    supported_formats: ClassVar[frozenset[ExtractFormat]] = frozenset(DIFFBOT_EXTRACT_FORMATS)
    default_format: ClassVar[ExtractFormat] = DIFFBOT_EXTRACT_DEFAULT_FORMAT

    base_url: ClassVar[str] = DIFFBOT_EXTRACT_BASE_URL
    extract_path: ClassVar[str] = DIFFBOT_EXTRACT_PATH
    env_api_key: ClassVar[str] = ENV_DIFFBOT_API_TOKEN
    api_key_param: ClassVar[str] = DIFFBOT_EXTRACT_TOKEN_PARAM
    http_method = "GET"

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        # On the client rather than in the payload, so the token stays out of anything that records a request's options.
        self._client_kwargs["params"] = {self.api_key_param: self.api_key}
        # httpx logs each request's URL at INFO; adding the same filter twice is a no-op.
        logging.getLogger("httpx").addFilter(_MASK_TOKEN)

    def _auth_headers(self, key: str) -> dict[str, str]:
        return {}

    def _raise_for_status(self, response: httpx.Response) -> None:
        # httpx writes the request URL into the error it raises, for a redirect as for a 4xx: take the token out first.
        if not response.is_success:
            response.request.url = _masked(response.request.url)
        super()._raise_for_status(response)

    def _extract(self, request: ExtractRequest, urls: list[str]) -> ExtractResponse:
        try:
            return super()._extract(request, urls)
        except httpx.RequestError as exc:
            _mask_request(exc)
            raise

    async def _aextract(self, request: ExtractRequest, urls: list[str]) -> ExtractResponse:
        try:
            return await super()._aextract(request, urls)
        except httpx.RequestError as exc:
            _mask_request(exc)
            raise

    def _build_payload(self, request: ExtractRequest, urls: list[str]) -> dict[str, Any]:
        formats = DIFFBOT_EXTRACT_FORMATS[self.format_of(request)]
        payload = build_payload(request, url=urls[0], **DIFFBOT_EXTRACT_FIXED, **formats)
        # provider_options={"useProxy": None} takes the field out, handing the choice of proxy back to Diffbot.
        return {name: value for name, value in payload.items() if value is not None}

    def _to_response(self, request: ExtractRequest, urls: list[str], payload: dict[str, Any]) -> ExtractResponse:
        body_format = self.format_of(request)
        objects = payload.get("objects") or []

        # Analyze answers 200 and reports a page it could not fetch in `errorCode`.
        if "errorCode" in payload or not objects:
            error = str(payload.get("error") or MSG_EXTRACT_UNSUCCESSFUL)
            return ExtractResponse(
                provider=self.name, failures=[ExtractFailure(url=urls[0], error=error)], raw=[payload]
            )

        page = objects[0]
        content = page.get(DIFFBOT_EXTRACT_RESULT_FIELDS[body_format])
        if not content:
            error = MSG_DIFFBOT_NO_TEXT.format(page_type=page.get("type"))
            return ExtractResponse(
                provider=self.name, failures=[ExtractFailure(url=urls[0], error=error)], raw=[payload]
            )

        document = ExtractedDocument(
            url=page.get("pageUrl") or urls[0],
            title=page.get("title") or "",
            content=content,
            format=body_format,
            extra={k: v for k, v in page.items() if k not in _MAPPED_OBJECT_FIELDS},
        )
        return ExtractResponse(provider=self.name, documents=[document], raw=[payload])


class DiffbotResearchProvider(HttpResearchProvider):
    """Runs agentic research on Diffbot's search agent, ``POST /v1/chat/completions``.

    The run happens inside the one request: it is sent streamed, so the
    connection stays alive however long the agent works, and read whole before
    answering. There is no run to poll or cancel afterwards.

    The answer is the agent's markdown as written, closing with its numbered
    source list; each entry of that list becomes a :class:`Citation` whose
    ``field`` is the marker the answer cites it by (``[2]``), the agent's note
    on it in ``extra``. ``raw`` is the stream's events, untouched, the agent's
    ``reasoning_content`` among them.

    No normalized option is mapped: the agent has no effort setting, and
    structured output is unchecked, so ``output_schema`` raises.
    """

    name: ClassVar[str] = PROVIDER_DIFFBOT
    supported_parameters: ClassVar[frozenset[str]] = frozenset()
    resumable: ClassVar[bool] = False

    base_url: ClassVar[str] = DIFFBOT_LLM_BASE_URL
    research_path: ClassVar[str] = DIFFBOT_RESEARCH_PATH
    env_api_key: ClassVar[str] = ENV_DIFFBOT_API_TOKEN
    api_key_prefix: ClassVar[str] = DIFFBOT_API_KEY_PREFIX

    def _start(self, request: ResearchRequest) -> ResearchProgress:
        return self._progress(request, self._post(self.research_path, self._build_payload(request)))

    async def _astart(self, request: ResearchRequest) -> ResearchProgress:
        return self._progress(request, await self._apost(self.research_path, self._build_payload(request)))

    def _build_payload(self, request: ResearchRequest) -> dict[str, Any]:
        payload = build_payload(
            request, model=DIFFBOT_RESEARCH_MODEL, messages=[{"role": "user", "content": request.query}]
        )
        # After provider_options: the reply is read as a stream, so a caller's stream=False would lose the answer.
        return {**payload, "stream": True}

    def _payload(self, response: httpx.Response) -> dict[str, Any]:
        """The stream's events in order, each decoded.

        An event that reports an error raises, and so does a stream that ends
        before a ``finish_reason``: a connection dropped mid-answer is a
        failure, not a short answer.
        """
        self._raise_for_status(response)
        events: list[dict[str, Any]] = []
        for line in data_lines(response.text):
            event = json.loads(line)
            if event.get("error"):
                raise ProviderError(self.name, MSG_DIFFBOT_RESEARCH_ERROR.format(error=event["error"]))
            events.append(event)
            if any(choice.get("finish_reason") for choice in event.get("choices") or []):
                return {"events": events}
        raise ProviderError(self.name, MSG_DIFFBOT_RESEARCH_CUT.format(count=len(events)))

    def _progress(self, request: ResearchRequest, payload: dict[str, Any]) -> ResearchProgress:
        response = self._to_response(request, payload)
        return ResearchProgress(job_id=response.request_id or "", state="completed", response=response)

    def _to_response(self, request: ResearchRequest, payload: dict[str, Any]) -> ResearchResponse:
        events: list[dict[str, Any]] = payload["events"]
        choices = [choice for event in events for choice in event.get("choices") or []]
        answer = "".join((choice.get("delta") or {}).get("content") or "" for choice in choices)
        headings = list(_SOURCES_HEADING.finditer(answer))
        sources = answer[headings[-1].end() :] if headings else ""
        truncated = any(choice.get("finish_reason") == DIFFBOT_RESEARCH_TRUNCATED for choice in choices)
        return ResearchResponse(
            provider=self.name,
            query=request.query,
            answer=answer or None,
            citations=[
                Citation(url=url, title=title, field=f"[{number}]", extra={"note": note} if note else {})
                for number, title, url, note in _SOURCE.findall(sources)
            ],
            outcome="partial" if truncated else "complete",
            request_id=next((event["id"] for event in events if event.get("id")), None),
            raw=events,
        )
