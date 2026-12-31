"""You.com search, research and answer: their endpoints, mappings, status table and answer fields.

Kept apart from :mod:`web_router.constants`, which every other provider's
settings share, so that file stops growing. The env var and the provider's
place in ``auto`` stay there, beside every other backend's.
"""

from __future__ import annotations

import re
from typing import Any

from web_router.types import ResearchEffort, ResearchState, SearchDepth
from web_router.types_answer import Recency

# --- You.com ----------------------------------------------------------------
# You.com publishes no Python SDK, so the wire details are ours to maintain.

YOU_BASE_URL = "https://ydc-index.io"
YOU_SEARCH_PATH = "/v1/search"
YOU_API_KEY_HEADER = "X-API-Key"
YOU_RESULT_SECTIONS = ("web", "news")
YOU_KNOWLEDGE_ANSWER_TYPE = "answer"

YOU_EXTRACTION_BY_DEPTH: dict[SearchDepth, dict[str, Any] | None] = {
    # You.com always returns snippets; extraction controls how much page body
    # comes with them. `full_page` yields markdown on its own -- sending the
    # documented `extraction_formats` alongside it is rejected with a 422.
    "lite": None,
    "fast": {"extraction_mode": "highlights"},
    "deep": {"extraction_mode": "full_page"},
}

# Verified live on 2026-10-16. Research lives on api.you.com, not on the
# ydc-index.io host search uses: there the same path answers 403. POST with
# `background` returns a task `queued` under `task_id`; GET reports it under
# `id` through `running` to `completed`, with the answer in `result.output`.
# No cancel is offered: POST .../cancel is a 404 and DELETE a 405. The
# `failed` and `cancelled` statuses, and a failed task's `error`, are from
# documentation: no live run reached either.

YOU_RESEARCH_BASE_URL = "https://api.you.com"
YOU_RESEARCH_PATH = "/v1/research"
YOU_RESEARCH_STATUS_PATH = "/v1/research/{job_id}"

YOU_RESEARCH_BACKGROUND = True
"""Always sent: without it the request blocks for the whole run, which a research job must not."""

YOU_RESEARCH_EFFORTS: dict[ResearchEffort, str] = {
    # `research_effort` runs lite, standard, deep and exhaustive against the
    # four normalized levels one for one, and defaults to standard, so an unset
    # effort sends nothing. `frontier` sits above exhaustive at well over twice
    # its price and runs for up to hours, so `max` stops at exhaustive; a caller
    # who wants frontier asks for it through `provider_options`.
    "low": "lite",
    "medium": "standard",
    "high": "deep",
    "max": "exhaustive",
}

YOU_RESEARCH_STATES: dict[str, ResearchState] = {
    "queued": "queued",
    "running": "running",
    "completed": "completed",
    "failed": "failed",
    "cancelled": "cancelled",
}

# Verified live on 2026-11-01. An answer is POST /v1/answer on api.you.com,
# the research host, answering in about two seconds with `answer` (markdown,
# citing as `[[1, 2]]`), `citations` -- only the sources the answer cites, in
# the order the markers count them from 1, each `{source, excerpts}` -- and
# `results.web`, every page considered, which carries the cited pages' titles.
# No request id. A query over 400 characters is a 422 naming the limit.

YOU_ANSWER_PATH = "/v1/answer"

YOU_ANSWER_PARAM_NAMES: dict[str, str] = {
    "include_domains": "include_domains",
    "exclude_domains": "exclude_domains",
    "country": "country",
}
"""Normalized parameter -> You.com field. Each was seen to apply live: an emergency-number question answered 999 for
GB and 911 for US.

``locale`` is left unmapped: ``language`` was accepted, but ``FR`` changed neither
the answer nor its sources, so nothing showed it doing what ``locale`` means.
"""

MSG_YOU_ANSWER_DOMAINS_EXCLUSIVE = (
    "You.com answers with one domain list, not both: send include_domains or exclude_domains."
)
"""Both domain lists answered 422 ``mutually_exclusive`` when sent together, so the pair is refused before the call."""

YOU_FRESHNESS_FIELD = "freshness"

YOU_RECENCY: dict[Recency, str] = {
    "day": "day",
    "week": "week",
    "month": "month",
    "year": "year",
}
"""You.com's own ``freshness`` values, used as is on search and the MCP tool; answer refuses ``day``
(``YOU_ANSWER_REFUSED_RECENCY``). Live, on answer, ``week`` kept every result to the last two weeks' pages."""

YOU_ANSWER_REFUSED_RECENCY: frozenset[Recency] = frozenset({"day"})
"""Recency the answer refuses: live (2026-11-09 to 11-10), ``freshness=day`` cited pages two to five days old."""

MSG_YOU_ANSWER_RECENCY = (
    "You.com answers with recency 'day' citing pages several days old, so it is refused: ask for 'week' or wider, "
    "or name another vendor -- see the answer table at https://docs.webrouter.net/providers#answer."
)

YOU_ANSWER_MARKER = re.compile(r"\[\[(\d+(?:,\s*\d+)*)\]\]")
"""A citation marker in the answer: ``[[1, 2]]``, numbering ``citations`` from 1."""

# Search (you.com/docs/api-reference/search/v1-search). `country` and
# `language` take fixed lists and answer 422 for anything else; the MCP tool's
# inline `loc:` and `lang:` accept any value and drop an unknown one silently,
# so both are held to the lists before the call.

YOU_SEARCH_PARAM_NAMES: dict[str, str] = {
    "max_results": "count",
    "include_domains": "include_domains",
    "exclude_domains": "exclude_domains",
}
"""Normalized parameter -> You.com field. ``search_depth`` maps to ``extraction``, ``country`` and ``locale`` onto
the fixed lists below, ``recency`` onto ``freshness``. The two domain lists cannot be sent together."""

YOU_SEARCH_PARAMETERS = frozenset({*YOU_SEARCH_PARAM_NAMES, "search_depth", "country", "locale", "recency"})

YOU_COUNTRIES = frozenset(
    {
        "AR", "AU", "AT", "BE", "BR", "CA", "CL", "DK", "FI", "FR", "DE", "HK", "IN", "ID", "IT", "JP", "KR", "MY",
        "MX", "NL", "NZ", "NO", "CN", "PL", "PT", "PH", "RU", "SA", "ZA", "ES", "SE", "CH", "TW", "TR", "GB", "US",
    }
)  # fmt: skip
"""The 36 ISO codes You.com's ``country`` takes; another is refused before the call."""

MSG_YOU_SEARCH_VALUES = (
    "You.com searches only the countries and languages it lists: country at "
    + ", ".join(sorted(YOU_COUNTRIES))
    + ", and locale at a language "
    "it lists (see its language list; pt and zh alone are refused, as each could be either of two). Ask for one of "
    "those, leave it unset, or name another vendor -- see the search table at https://docs.webrouter.net/providers#search."
)

YOU_DOMAIN_LIMITS: dict[str, int] = {"include_domains": 500, "exclude_domains": 5000}
"""The most entries each domain list takes. Checked live on 2026-11-24: 500 and 5,000 were served with the last entry
honored, and one more in either list answered 422 "invalid request parameter(s)"."""

# Checked live on 2026-11-24 against the REST API: include_domains=["github.com/python"] returned the same 10
# results as github.com, 2 of them under /python, and exclude_domains=["github.com/python"] dropped every
# github.com result.
MSG_YOU_SEARCH_DOMAINS = (
    "You.com matches a domain filter on the host alone and ignores a path, so each entry must be a host name with no"
    " path (github.com, not github.com/python); it also searches with one domain list, not both, of at most"
    f" {YOU_DOMAIN_LIMITS['include_domains']:,} include_domains or {YOU_DOMAIN_LIMITS['exclude_domains']:,}"
    " exclude_domains."
)
"""Why ``you`` refuses a domain with a path, both domain lists at once, or a list past its limit."""

# The MCP tool `you-search` (tools/list on api.you.com/mcp/free, and keyless calls
# on 2026-12-23) takes `query`, `count` and `freshness` alone, and ignores any other
# argument in silence, as it does the documented `_meta` and X-Search-Exclude-Domains
# overrides for `exclude_domains`.
# It reads `loc:`, `lang:` and `site:` in the query and strips them (metadata.query
# came back without them), and several `site:` keep each site. `-site:` stays in the
# query and is applied: seven queries excluding 1 to 25 sites returned none of them.
# A trailing slash on either is the host it follows.

# Checked keyless on 2026-11-20: a site: with a path keeps the host and drops the
# path (site:github.com/python returned 0 of 10 results under /python, Exa 10 of 10).
# On 2026-12-23 a -site: with a path was applied for one path and ignored for another:
# "coffee" lost en.wikipedia.org/wiki/Coffee to -site:en.wikipedia.org/wiki, and kept
# it with -site:en.wikipedia.org/wiki/Coffee.

MSG_YOU_MCP_SITE_HOST = (
    "A domain filter goes into the query as site: or -site:, where You.com does not reliably apply a path, so"
    " each must be a host name with no path (github.com, not github.com/python). you-mcp takes one of"
    f" the two lists per call: at most {YOU_DOMAIN_LIMITS['include_domains']:,} include_domains,"
    " or as many exclude_domains as fit its query limit."
)
"""Why ``you-mcp`` refuses a domain that has a path or is not a host name, both lists at once, or too many."""

YOU_MCP_QUERY_MAX_CHARS = 400
YOU_MCP_QUERY_MAX_WORDS = 50
"""The longest query ``you-search`` takes; a longer one is an error naming the limit. Checked keyless on 2026-12-24:
it counts characters, not UTF-16 units (400 emoji answered, 401 did not), and each ``-site:`` with them."""

YOU_MCP_UNCOUNTED = re.compile(r'("[^"]*(?:"|\Z))|(?:(?<!\S)(?:site|lang|loc):\S*|\s)+', re.IGNORECASE)
"""A quoted phrase, in group 1, or what ``you-search`` counts as one space: whitespace and the operators it strips.

A phrase, an unclosed one running to the end, counts with its operators and each space between its words (spaces checked
keyless on 2026-12-30). So does any operator form it does not strip: ``-site:``, ``+site:`` and ``(site:``."""

YOU_MCP_ARGUMENTS = frozenset({"query", "count", YOU_FRESHNESS_FIELD})
"""Every argument ``you-search`` takes on the free endpoint, so the only ``provider_options`` that reach it."""

MSG_YOU_MCP_OPTIONS = (
    "You.com's free endpoint reads only " + ", ".join(sorted(YOU_MCP_ARGUMENTS)) + " in vendor_options, and ignores"
    " anything else without saying so. Drop it, or name a vendor that takes it."
)
"""Why ``you-mcp`` refuses a ``provider_options`` key the free endpoint would drop, such as ``safesearch``."""

MSG_YOU_MCP_QUERY_TOO_LONG = (
    "You.com's keyless search takes a query of at most {chars} characters and {words} words, and this one would be"
    " {length} characters and {count} words, any -site: in it counted. Shorten the query, exclude"
    " fewer domains, or use another vendor."
)

YOU_MCP_PARAM_NAMES: dict[str, str] = {"max_results": "count"}
"""Normalized parameter -> argument of ``you-search``; the other filters go into the query, below."""

YOU_MCP_LANGUAGE = "lang:{language}"
YOU_MCP_COUNTRY = "loc:{country}"
"""The inline operators ``you-search`` maps itself, appended to the query; values are You.com's list values."""
