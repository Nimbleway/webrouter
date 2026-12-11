"""Nimble's fixed values that :mod:`web_router.constants` does not hold, kept apart so it does not grow.

Among them is Nimble's own wording that the provider reads: the source index a research run without trust ends
its prose with.
"""

from __future__ import annotations

import re

NIMBLE_AUTH_HEADER = "Authorization"
"""The header a key is sent in; a keyless call omits it, which Nimble serves on its keyless tier."""

MSG_NIMBLE_LITE_RECENCY = (
    "Nimble's lite depth does not filter by recency; ask for search_depth 'fast' or 'deep', leave recency unset, "
    "or name another provider."
)
"""Checked live 2026-11-24: ``recency='day'`` left lite's results unchanged and replaced standard's."""

NIMBLE_INDEX_HEADING = re.compile(r"^[ \t#*_]*source index[*_]*:?[*_]*[ \t]*$", re.IGNORECASE | re.MULTILINE)
"""The line the prose's own source list starts after, as Nimble writes it: ``Source index:``."""

NIMBLE_INDEX_ENTRY = re.compile(
    r"^[ \t]*(?:[-*][ \t]*)?\[(\d+)\][^\n]*?(https?://(?:[^\s()\]>]|\([^\s()]*\))+)", re.MULTILINE
)
"""One line of that list: its number, then the first URL on the line, keeping a balanced ``(...)`` in it."""

NIMBLE_MARKER = "[{number}]"
"""How the prose cites list entry ``number`` inline."""

NIMBLE_CLIENT_SOURCE = "webrouter_oss"
"""The ``X-Client-Source`` the clients built here send, so Nimble attributes their calls (keyless ones above all) to
WebRouter. A label only, never a credential; a caller's own client keeps its own."""

# The REST paths the Nimble client calls, under ``NIMBLE_BASE_URL``; ``{name}``-style ids are filled in quoted.
NIMBLE_PATH_SEARCH = "/v2/search"
NIMBLE_PATH_EXTRACT = "/v2/extract"
NIMBLE_PATH_TEMPLATES = "/v2/extract/templates"
NIMBLE_PATH_TEMPLATE = "/v2/extract/templates/{name}"
NIMBLE_PATH_TEMPLATE_RUN = "/v2/extract/templates/run"
NIMBLE_PATH_AGENT_RUNS = "/v2/agents/runs"
NIMBLE_PATH_AGENT_RUN = "/v2/agents/{agent_id}/runs/{run_id}"
NIMBLE_PATH_AGENT_RUN_RESULT = "/v2/agents/{agent_id}/runs/{run_id}/result"
NIMBLE_JSON_HEADERS = {"Accept": "application/json", "Content-Type": "application/json"}
"""What every Nimble request sends and accepts."""

NIMBLE_BASE_URL = "https://sdk.nimbleway.com"
"""Nimble's API host, unless ``NIMBLE_BASE_URL`` names another where the environment is read."""

NIMBLE_SDK_CLIENT_DEPRECATED = (
    "Passing an AsyncNimble from nimble-python as async_client is deprecated; pass an httpx.AsyncClient that "
    "carries your Authorization header instead (or web_router.providers.nimble.AsyncNimbleClient)."
)
"""Warned once per provider handed Nimble's own client, which still works, read through its public settings."""

ENV_NIMBLE_CUSTOM_HEADERS = "NIMBLE_CUSTOM_HEADERS"
"""Headers to add to every Nimble request, one ``Name: value`` per line; read only where the environment is."""

NIMBLE_DEFAULT_TIMEOUT_SECONDS = 180.0
"""Each Nimble request's limit when none is given: three minutes, as Nimble's own client allows.

Research on clients it builds itself reads two minutes instead.
"""

NIMBLE_CONNECT_TIMEOUT_SECONDS = 5.0
"""The part of that limit for opening the connection."""

NIMBLE_DEFAULT_MAX_RETRIES = 2
"""Tries after the first for a request that failed in a way worth retrying."""

NIMBLE_MAX_CONNECTIONS = 100
NIMBLE_MAX_KEEPALIVE_CONNECTIONS = 20
"""The connection pool of a client built here."""

NIMBLE_INITIAL_RETRY_DELAY = 0.5
NIMBLE_MAX_RETRY_DELAY = 8.0
"""The backoff between tries, in seconds: doubling from the first, never past the second, less up to a quarter."""

NIMBLE_MAX_RETRY_AFTER = 60.0
"""The longest ``Retry-After`` honoured as asked, in seconds; a longer one falls back to the backoff."""

NIMBLE_RETRY_STATUSES = frozenset({408, 409, 429})
"""Statuses retried besides every 5xx: a request timeout, a lock timeout, a rate limit."""

NIMBLE_SHOULD_RETRY_HEADER = "x-should-retry"
"""Nimble's own say on retrying an error answer, ``true`` or ``false``; it wins over the status."""

NIMBLE_BEARER = "Bearer "
"""How the key is sent in ``Authorization``."""

NIMBLE_CLIENT_SOURCE_HEADER = "X-Client-Source"
"""The header carrying :data:`NIMBLE_CLIENT_SOURCE`."""

ENV_NIMBLE_BASE_URL = "NIMBLE_BASE_URL"
"""Another host for Nimble's API, read only where the environment is."""

NIMBLE_SEARCH_FIELDS = frozenset(
    {
        "content_type",
        "country",
        "deep_search",
        "end_date",
        "exclude_domains",
        "focus",
        "full_content",
        "include_answer",
        "include_domains",
        "locale",
        "max_results",
        "max_subagents",
        "output_format",
        "query",
        "search_depth",
        "start_date",
        "time_range",
    }
)
"""The body fields ``/v2/search`` declares, as Nimble's OpenAPI spec lists them; a mapped option must be one."""
