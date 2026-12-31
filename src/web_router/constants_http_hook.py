"""The HTTP policy hook: its wire format's version and limits, its MCP variables, and what its errors say."""

from __future__ import annotations

HOOK_SCHEMA = 1
HOOK_BEFORE_CALL = "before_call"
HOOK_AFTER_CALL = "after_call"
HOOK_ALLOW = "allow"
HOOK_DENY = "deny"
HOOK_FILTER = "filter"
HOOK_TIMEOUT_S = 5.0
HOOK_STOP_STATUSES = frozenset({401, 403, 404})
"""Statuses that mean the token or the URL is wrong: the call stops, whatever ``fail_open`` says."""

HOOK_QUERY_FIELDS = ("query", "task", "prompt")
"""Where a request holds the text it sends a backend."""
HOOK_URL_FIELDS = ("urls", "url", "start_url")
"""Where a request holds the URLs it opens."""
HOOK_FREE_FORM_FIELDS = frozenset({"inputs", "endpoint", "path"})
"""What marks a live data run or a data API call, which can hold a URL under any name: all of its URLs are sent."""
HOOK_COUNTS = {
    "results": "result_count",
    "documents": "document_count",
    "steps": "step_count",
    "records": "record_count",
}
"""The count an MCP result shows of each list, lowered by the entries removed from it."""

ENV_MCP_HOOK_URL = "WEB_ROUTER_MCP_HOOK_URL"
ENV_MCP_HOOK_TOKEN = "WEB_ROUTER_MCP_HOOK_TOKEN"

MSG_HOOK_URL = (
    "HttpHook's url, or WEB_ROUTER_MCP_HOOK_URL, must be an https URL (plain http only to localhost) with no "
    "credentials, query or fragment."
)
MSG_HOOK_TOKEN = "HttpHook's token, or WEB_ROUTER_MCP_HOOK_TOKEN, must be visible ASCII with no spaces."
MSG_HOOK_TIMEOUT = "HttpHook's timeout_s must be a positive, finite number of seconds."
MSG_HOOK_URL_UNSET = "WEB_ROUTER_MCP_HOOK_TOKEN is set without WEB_ROUTER_MCP_HOOK_URL; set both, or neither."
MSG_HOOK_REFUSED = "The policy service refused the check (HTTP {status}). Check its URL and token."
HOOK_WHY_UNREADABLE = "a reply this hook cannot read"
HOOK_KEPT_URL = "a page it drops cannot be taken out of the result"
LOG_HOOK_UNMATCHED = "The policy service dropped URLs the response does not have: ignored %d URL(s)."
