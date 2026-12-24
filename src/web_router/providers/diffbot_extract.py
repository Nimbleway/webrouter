"""Diffbot extraction, over the Extract (Analyze) API.

Talks to the REST endpoint directly: web-router uses a few fields of it,
which an SDK dependency would not simplify. :class:`DiffbotExtractProvider`
reads a page. Install with the ``extract`` extra. Reads ``DIFFBOT_API_TOKEN``
unless a key is passed explicitly.

Slim by design: only ``format`` is mapped, and Analyze's other parameters are
reachable through ``provider_options``.
"""

from __future__ import annotations

import contextlib
import logging
from typing import Any, ClassVar

import httpx

from web_router.constants import ENV_DIFFBOT_API_TOKEN, MSG_EXTRACT_UNSUCCESSFUL, PROVIDER_DIFFBOT
from web_router.constants_diffbot import (
    DIFFBOT_EXTRACT_BASE_URL,
    DIFFBOT_EXTRACT_DEFAULT_FORMAT,
    DIFFBOT_EXTRACT_FIXED,
    DIFFBOT_EXTRACT_FORMATS,
    DIFFBOT_EXTRACT_MASK,
    DIFFBOT_EXTRACT_PATH,
    DIFFBOT_EXTRACT_RESULT_FIELDS,
    DIFFBOT_EXTRACT_TOKEN_PARAM,
    MSG_DIFFBOT_NO_TEXT,
)
from web_router.providers._http import HttpExtractProvider
from web_router.providers._utils import build_payload
from web_router.types import (
    EXTRACT_FORMAT_ONLY,
    ExtractedDocument,
    ExtractFailure,
    ExtractFormat,
    ExtractRequest,
    ExtractResponse,
)

_MAPPED_OBJECT_FIELDS = frozenset({"pageUrl", "title", *DIFFBOT_EXTRACT_RESULT_FIELDS.values()})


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
