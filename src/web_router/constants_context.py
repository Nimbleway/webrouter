"""Context Search's fixed endpoint, count bound and safe failure message."""

from __future__ import annotations

import re

CONTEXT_BASE_URL = "https://api.context.dev"
CONTEXT_SEARCH_PATH = "/v1/web/search"
CONTEXT_API_KEY_PREFIX = "Bearer "
CONTEXT_MAX_RESULTS = 100
CONTEXT_HIGHLIGHTS_SUCCESS = "SUCCESS"
CONTEXT_HIGHLIGHTS_NOT_REQUESTED = "NOT_REQUESTED"
# RFC 9110 field syntax permits opaque obs-text and internal SP/HTAB, not edge whitespace.
CONTEXT_HEADER_NAME = re.compile(rb"[!#$%&'*+\-.^_`|~0-9A-Za-z]+")
CONTEXT_HEADER_VALUE = re.compile(rb"(?:[\x21-\x7e\x80-\xff]+(?:[ \t]+[\x21-\x7e\x80-\xff]+)*)?")
MSG_CONTEXT_FAILED = "Context.dev search could not complete the request."
MSG_CONTEXT_HTTP_FAILED = MSG_CONTEXT_FAILED + " (HTTP {status})"
MSG_CONTEXT_REDIRECTS = "Context.dev search refuses follow_redirects=True; set base_url to the intended host."
MSG_CONTEXT_HEADERS = "Context.dev search requires valid HTTP header names and values."
