"""Epochal Live Search: its endpoint, limits and the option mappings.

Kept apart from :mod:`web_router.constants`, as the other newer backends' are,
so that file stops growing. The env var and provider name stay there, beside
every other backend's.
"""

from __future__ import annotations

from typing import Any

from web_router.types_options import SearchDepth

# POST /v1/search (docs.epochal.com/docs/search), authenticated with the x-api-key header. Mapped from Epochal's
# reference; not yet checked against the live API, which refuses requests from outside the United States.

EPOCHAL_BASE_URL = "https://api.epochal.com"
EPOCHAL_SEARCH_PATH = "/v1/search"
EPOCHAL_API_KEY_HEADER = "x-api-key"

EPOCHAL_REGION_REFUSAL = "url_not_allowed"
"""The error ``type`` of the 403 sent to a caller outside the United States, whatever key the call carried."""

EPOCHAL_SEARCH_PARAMETERS = frozenset(
    {"max_results", "include_domains", "exclude_domains", "country", "locale", "recency", "search_depth"}
)
"""What Epochal search maps.

``max_results`` goes to ``num_results``, ``locale`` to ``languages`` as its one
tag, ``recency`` to ``published_after`` and ``search_depth`` to the size of the
text that comes back (see ``EPOCHAL_DEPTH``); the rest are renamed.

``effort`` stays unmapped and raises: Live Search has one mode. ``index`` too:
``categories`` is close to it, and reachable through ``provider_options``.
"""

EPOCHAL_SEARCH_NAMES = {
    "include_domains": "domains",
    "exclude_domains": "exclude_domains",
    "country": "location",
}

EPOCHAL_MAX_RESULTS = 20
"""The most results one search returns; a larger ``max_results`` is sent as this, since Epochal refuses more."""

EPOCHAL_MAX_DOMAINS = 200
"""The most entries ``domains`` and ``exclude_domains`` take between them; more is a 400, so it is refused here."""

MSG_EPOCHAL_DOMAINS = (
    f"Epochal takes at most {EPOCHAL_MAX_DOMAINS} domains across both lists, and no domain in both of them."
)

MSG_EPOCHAL_NO_RESULTS = "Epochal answered without a results list (fields: {fields})"
"""A 200 always carries the list, empty when nothing matched, so a body without one is a reply this cannot read."""

EPOCHAL_DATE_FORMAT = "%Y-%m-%dT00:00:00Z"
"""``published_after`` is an RFC 3339 timestamp: the start of the window's first day, in UTC."""

EPOCHAL_DEPTH: dict[SearchDepth, dict[str, Any]] = {
    "lite": {"max_snippet_characters": 500},
    "fast": {"max_snippet_characters": 3_000},
    "deep": {"include_text": True},
}
"""``search_depth`` as the longest snippet Epochal may return, or the page's text for ``deep``.

Unset, Epochal sizes the snippet to the page.
"""
