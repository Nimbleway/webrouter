"""Diffbot's endpoints and option mappings: Web Search, Extract (Analyze) and the search agent.

Kept apart from :mod:`web_router.constants`, as the other newer backends' are,
so that file stops growing. The env var and provider name stay there, beside
every other backend's.
"""

from __future__ import annotations

from typing import Any

from web_router.types import ExtractFormat

# Each checked against the live API on 2026-12-11.

# --- Web Search ---------------------------------------------------------------
# POST /api/v1/web_search (diffbot.com/docs/web-search/post), a Bearer token in the Authorization header.

DIFFBOT_LLM_BASE_URL = "https://llm.diffbot.com"
DIFFBOT_SEARCH_PATH = "/api/v1/web_search"
DIFFBOT_API_KEY_PREFIX = "Bearer "

DIFFBOT_SEARCH_PARAMETERS = frozenset({"max_results"})
"""What Diffbot search maps: ``max_results``, sent as ``size``.

Diffbot answers with at most 400 results however many are asked for, without an
error. Its date and site filters are operators written into the query text
(``after:``, ``before:``, ``site:``), not fields, so the shared filters raise
rather than run unfiltered until each is mapped onto its operator.
"""

DIFFBOT_SEARCH_NAMES = {"max_results": "size"}

DIFFBOT_SEARCH_RESULTS_FIELD = "search_results"

MSG_DIFFBOT_NO_RESULTS = "Diffbot answered without a search_results list (fields: {fields})"
"""A 200 body with no ``search_results`` list is a reply this mapping cannot read, not a search that found nothing."""

# --- Extract ------------------------------------------------------------------
# GET /v3/analyze (diffbot.com/docs/extract/analyze). The token travels as the `token` query parameter: the
# endpoint answers 401 to the same token in an Authorization header.

DIFFBOT_EXTRACT_BASE_URL = "https://api.diffbot.com"
DIFFBOT_EXTRACT_PATH = "/v3/analyze"
DIFFBOT_EXTRACT_TOKEN_PARAM = "token"
DIFFBOT_EXTRACT_MASK = "***"

DIFFBOT_EXTRACT_FIXED: dict[str, Any] = {"useProxy": "none"}
"""Sent with every call: without it Diffbot proxies some domains on its own, at two credits a page rather than one."""

DIFFBOT_EXTRACT_FORMATS: dict[ExtractFormat, dict[str, Any]] = {
    "markdown": {"mode": "llm"},
    "text": {},
}
"""Normalized format -> the query parameters that ask for it.

``mode=llm`` returns the whole page as markdown in the object's ``content``.
Without it Analyze classifies the page and returns that type's fields, the
plain ``text`` among them for the types that have one.
"""

DIFFBOT_EXTRACT_DEFAULT_FORMAT: ExtractFormat = "markdown"

DIFFBOT_EXTRACT_RESULT_FIELDS: dict[ExtractFormat, str] = {
    "markdown": "content",
    "text": "text",
}
"""Normalized format -> the field of the first object that carries the body."""

MSG_DIFFBOT_NO_TEXT = (
    "Diffbot classified this page as {page_type!r}, a type it returns no plain text for; ask for markdown instead"
)

# --- Research -----------------------------------------------------------------
# POST /v1/chat/completions with the search agent's model, OpenAI's chat completions shape, streamed.

DIFFBOT_RESEARCH_PATH = "/v1/chat/completions"
DIFFBOT_RESEARCH_MODEL = "diffbot-search-agent"

DIFFBOT_RESEARCH_TRUNCATED = "length"
"""The ``finish_reason`` of an answer that stopped at the output limit."""

MSG_DIFFBOT_RESEARCH_ERROR = "Diffbot's search agent reported an error mid-stream: {error}"
MSG_DIFFBOT_RESEARCH_CUT = "Diffbot's search agent stream ended before a finish_reason, after {count} events"
"""A stream that stops short is a dropped connection, not a short answer."""
