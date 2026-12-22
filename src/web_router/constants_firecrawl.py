"""Firecrawl extract and search: the endpoints, limits and option mappings.

Kept apart from :mod:`web_router.constants`, as the other newer backends' are,
so that file stops growing. The env var and the provider name stay there,
beside every other backend's.
"""

from __future__ import annotations

from typing import Any

from web_router.types import ExtractFormat
from web_router.types_options import SearchDepth

# --- Extract ------------------------------------------------------------------
# Verified live keyless on 2026-10-01: the request body and the
# `success` / `data.<format>` response for markdown and html. The keyed path
# differs only by its Bearer header.

FIRECRAWL_BASE_URL = "https://api.firecrawl.dev"
FIRECRAWL_EXTRACT_PATH = "/v2/scrape"
FIRECRAWL_API_KEY_PREFIX = "Bearer "

FIRECRAWL_EXTRACT_FORMATS: dict[ExtractFormat, str] = {
    # Normalized format -> the `formats` entry to ask for, which is also the key
    # under `data` the body lands in.
    "markdown": "markdown",
    "html": "html",
}

FIRECRAWL_EXTRACT_DEFAULT_FORMAT: ExtractFormat = "markdown"

# --- Search -------------------------------------------------------------------
# POST /v2/search (docs.firecrawl.dev/api-reference/endpoint/search), the host
# and Bearer key extract uses. Checked against the live API on 2026-11-24: v2
# answers {"query", "limit"} with the same hits as /v1/search, which now answers
# with a deprecation warning.

FIRECRAWL_SEARCH_PATH = "/v2/search"

FIRECRAWL_SEARCH_NAMES: dict[str, str] = {"include_domains": "includeDomains", "exclude_domains": "excludeDomains"}
"""Normalized parameter -> Firecrawl search field, sent as the caller set it.

Checked keyless on 2026-12-04: ``includeDomains: ["python.org"]`` kept every
result on python.org and its subdomains (docs.python.org, www.python.org), and
``excludeDomains: ["python.org"]`` on the same query returned none of them.
"""

FIRECRAWL_SEARCH_PARAMETERS = frozenset({"max_results", "search_depth", "safe_search", *FIRECRAWL_SEARCH_NAMES})
"""What Firecrawl search maps: ``max_results`` as ``limit``, ``search_depth``, ``safe_search`` as the ``safe``
switch, and the two domain lists.

``lite`` cuts each result's description to a snippet; ``deep`` adds
``scrapeOptions``, so Firecrawl reads every result's page and returns its
markdown. Firecrawl has no size between the two, so ``fast`` raises. Date,
country and language filters are reachable through ``provider_options``
(``tbs``, ``location``, ``country``) but not mapped, so they raise too.
"""

FIRECRAWL_QUERY_MAX_CHARS = 2048
"""The longest query Firecrawl searches, counting the ``site:`` operators it adds for the domain lists.

Firecrawl's API reference lists ``maxLength: 500`` for ``query`` (read on 2026-12-08), but the live API
accepted 2,048 in the probes below. Checked keyless on 2026-12-04: a query of 2,048
characters with its operators returned results, and one of 2,049, with either
list or with none, answered ``success: true`` with no results and no credits
used. So a longer one is refused before it is sent, never cut. Firecrawl counts
UTF-16 code units, as JavaScript measures a string: on 2026-12-07 a query of
2,048 code points holding one emoji came back empty, and the same query one
letter shorter returned results.
"""

MSG_FIRECRAWL_SEARCH_DOMAINS = (
    "Firecrawl search filters on one domain list, not both, and each entry must be a host name with no"
    " protocol or path (github.com, not github.com/python)."
)
"""Why Firecrawl refuses a domain list: it answers 400 to both lists at once, or to an entry with a path."""

MSG_FIRECRAWL_QUERY_TOO_LONG = (
    "Firecrawl searches a query of at most {chars} characters (an emoji counts as two), and this one would be {length};"
    " include_domains and exclude_domains are added to the query as site: operators and count toward it."
    " Shorten the query, drop some domains, or use another provider."
)

FIRECRAWL_MAX_LIMIT = 100
"""The most results one search returns; a larger ``max_results`` is sent as this."""

FIRECRAWL_DEPTH: dict[SearchDepth, dict[str, Any]] = {
    "lite": {},
    "deep": {"scrapeOptions": {"formats": ["markdown"]}},
}
"""The body each ``search_depth`` level adds. ``lite`` adds nothing: the cut is made here, on the description."""

FIRECRAWL_SEARCH_BODY_FIELD = "markdown"
"""Where a scraped result carries its page, when ``deep`` asked for one."""

FIRECRAWL_WEB_RESULTS = "web"
"""The ``data`` key holding the web results; ``news`` and ``images`` answer only when ``sources`` asks for them."""

MSG_FIRECRAWL_SEARCH_UNSUCCESSFUL = "Firecrawl search did not succeed: {error}"
"""A 200 body with ``success: false``: Firecrawl reports a refused search there, not in the status."""

MSG_FIRECRAWL_NO_RESULTS = "Firecrawl answered without a data object (fields: {fields})"
"""A 200 body with no ``data`` object is a reply this mapping cannot read, not a search that found nothing."""
