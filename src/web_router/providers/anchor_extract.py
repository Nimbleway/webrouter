"""Anchor extract: a page's rendered HTML, over the Web Unlocker.

Talks to ``POST /v1/tools/fetch/webpage`` directly, as the session and browse
providers in :mod:`web_router.providers.anchor` and
:mod:`web_router.providers.anchor_browse` talk to theirs, and reads
``ANCHOR_API_KEY`` the same way. Install with the ``extract`` extra.

Checked live on 2026-12-28, by the tests in
``tests/providers/test_anchor_extract_live.py``: a plain page, a page built by
JavaScript and one behind a Cloudflare challenge came back as HTML, a host that
does not resolve answered 422, and a PDF and a JSON document came back under
their own content type. Neither is a page, so each is a failure, with its body
kept whole in ``raw``. Only ``format`` is mapped. The unlocker's one option,
``options.return_partial_on_timeout``, is reachable through ``provider_options``.
"""

from __future__ import annotations

import base64
from typing import Any, ClassVar

import httpx

from web_router.constants import ENV_ANCHOR_API_KEY, PROVIDER_ANCHOR
from web_router.constants_anchor import (
    ANCHOR_API_KEY_HEADER,
    ANCHOR_BASE_URL,
    ANCHOR_BINARY_ENCODING,
    ANCHOR_EXTRACT_PATH,
    ANCHOR_EXTRACT_TIMEOUT,
    ANCHOR_UNTYPED,
    MSG_ANCHOR_NOT_HTML,
)
from web_router.constants_extract import EXTRACT_CONTENT_TYPE_HEADER
from web_router.providers._http import HttpExtractProvider
from web_router.providers._utils import build_payload, is_html
from web_router.types import (
    EXTRACT_FORMAT_ONLY,
    ExtractedDocument,
    ExtractFailure,
    ExtractFormat,
    ExtractRequest,
    ExtractResponse,
)


class AnchorExtractProvider(HttpExtractProvider):
    """Fetches a page's rendered HTML through Anchor's Web Unlocker.

    Anchor loads the page in one of its browsers behind a residential proxy,
    runs its JavaScript and solves a bot challenge that stands in front of it,
    so no session is opened and none is left to release. It bills a fetch that
    answers 200 and nothing else.

    Anchor reports no status for the page itself. A site's own error page comes
    back as a document with ``status_code`` unset, and a page still loading at
    Anchor's deadline comes back as rendered so far unless
    ``options.return_partial_on_timeout`` is switched off.
    """

    name: ClassVar[str] = PROVIDER_ANCHOR
    supported_parameters: ClassVar[frozenset[str]] = EXTRACT_FORMAT_ONLY
    supported_formats: ClassVar[frozenset[ExtractFormat]] = frozenset({"html"})
    # The unlocker has no format field: it returns the rendered HTML alone.
    default_format: ClassVar[ExtractFormat] = "html"

    base_url: ClassVar[str] = ANCHOR_BASE_URL
    extract_path: ClassVar[str] = ANCHOR_EXTRACT_PATH
    env_api_key: ClassVar[str] = ENV_ANCHOR_API_KEY
    api_key_header: ClassVar[str] = ANCHOR_API_KEY_HEADER

    def __init__(self, *, timeout: float = ANCHOR_EXTRACT_TIMEOUT, **kwargs: Any) -> None:
        super().__init__(timeout=timeout, **kwargs)

    def _build_payload(self, request: ExtractRequest, urls: list[str]) -> dict[str, Any]:
        return build_payload(request, url=urls[0])

    def _payload(self, response: httpx.Response) -> dict[str, Any]:
        # A fetch answers with the body itself, not JSON about it, so the body
        # and its type are kept as the two things there are to know.
        self._raise_for_status(response)
        content_type = response.headers.get(EXTRACT_CONTENT_TYPE_HEADER, "")
        if is_html(content_type):
            return {"content": response.text, "content_type": content_type}
        return {**_kept(response.content), "content_type": content_type}

    def _to_response(self, request: ExtractRequest, urls: list[str], payload: dict[str, Any]) -> ExtractResponse:
        if not is_html(payload["content_type"]):
            error = MSG_ANCHOR_NOT_HTML.format(content_type=payload["content_type"] or ANCHOR_UNTYPED)
            failure = ExtractFailure(url=urls[0], error=error)
            return ExtractResponse(provider=self.name, failures=[failure], raw=[payload])

        # The unlocker does not echo the URL or report the page's status, so
        # the one asked for labels the document and ``status_code`` stays unset.
        document = ExtractedDocument(url=urls[0], content=payload["content"], format=self.format_of(request))
        return ExtractResponse(provider=self.name, documents=[document], raw=[payload])


def _kept(body: bytes) -> dict[str, str]:
    """A body that is not a page, whole, for ``raw``: as text when it is UTF-8, else Base64 with its ``encoding``."""
    try:
        return {"content": body.decode()}
    except UnicodeDecodeError:
        return {"content": base64.b64encode(body).decode("ascii"), "encoding": ANCHOR_BINARY_ENCODING}
