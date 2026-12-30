"""Bright Data's Web Unlocker: its endpoint, JSON envelope, extract formats and error headers.

Kept apart from :mod:`web_router.constants`, as the other backends' are, so that
file stops growing; it still re-exports each name. The env vars and the provider
name stay there, beside every other backend's.

Extract only: the Web Unlocker fetches a URL through Bright Data's network.
Verified live on 2026-11-03. See tests/providers/test_brightdata.py.
"""

from __future__ import annotations

from typing import Any

from web_router.types import ExtractFormat

BRIGHTDATA_BASE_URL = "https://api.brightdata.com"
BRIGHTDATA_EXTRACT_PATH = "/request"
BRIGHTDATA_API_KEY_PREFIX = "Bearer "

BRIGHTDATA_RESPONSE_FORMAT = "json"
"""Always ask for the JSON envelope, never ``format="raw"``.

``raw`` returns the fetched page as the HTTP body itself -- no status code, no
headers, and not JSON, so decoding it would fail. The envelope carries the same
body under ``body`` plus the target's status and headers, which is strictly more
to normalize from. Bright Data's own reference shows the envelope beside a
``raw`` request, which reads as though ``raw`` returned it too; it does not.
"""

BRIGHTDATA_EXTRACT_FORMATS: dict[ExtractFormat, dict[str, Any]] = {
    # `data_format` post-processes what the unlocker fetched; absent, the
    # envelope's `body` holds the page's own HTML.
    "html": {},
    "markdown": {"data_format": "markdown"},
}

BRIGHTDATA_EXTRACT_DEFAULT_FORMAT: ExtractFormat = "html"

BRIGHTDATA_ERROR_HEADER = "x-brd-error"
"""The envelope header in which the unlocker says why it could not fetch the page.

Seen live on 2026-10-16: an unresolvable host answers 200 with an envelope whose
``status_code`` is 502, ``body`` is empty, and this header holds the reason. A
target that answers an error page of its own carries no such header -- that page
was fetched, and stays a document with the target's status.
"""

BRIGHTDATA_ERROR_CODE_HEADER = "x-brd-error-code"
"""The short code beside :data:`BRIGHTDATA_ERROR_HEADER` (``proxy_error`` live).

Read on its own too, so a failure that names only a code is still a failure.
"""
