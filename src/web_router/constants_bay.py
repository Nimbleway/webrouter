"""Bay policy checks: environment variables, limits, the wire fields and messages."""

from __future__ import annotations

ENV_BAY_URL = "BAY_URL"
"""The Hook URL Bay gives you, posted to exactly as given. Read from the process environment only."""
ENV_BAY_API_KEY = "BAY_API_KEY"
"""The credential Bay issues for it, sent as a bearer key."""

BAY_TIMEOUT_S = 2.0
"""The longest one check waits for Bay."""
BAY_PIECE_CHARS = 16_000
"""The most content in one result sent to Bay: a longer one goes as several, so all of it is checked."""
BAY_OVERLAP_CHARS = 500
"""How much of a piece the next one repeats, so a secret or an instruction on a cut is whole in one of them."""
BAY_FIELD_CHARS = 2_000
"""The longest url, title or description sent as a field of its own: a longer one goes with the content."""
BAY_STOP_STATUSES = frozenset({401, 403, 404})
"""Statuses that mean the key, the URL or Bay's setup is wrong: the call stops instead of going through."""
BAY_TOO_BIG = 413
"""The status that has a results check sent again in halves; a check it cannot halve is blocked."""
BAY_TOO_BIG_REASON = "too large for Bay to check"

BAY_CALLER_LIBRARY = {"client": "webrouter"}
BAY_CALLER_MCP = {"client": "webrouter-mcp"}

BAY_PRODUCT = {
    "search": "search",
    "answer": "search",
    "research": "search",
    "extract": "extract",
    "browse": "extract",
    "fetch_raw": "extract",
    "research_status": "search",
    "browse_status": "extract",
}
BAY_PRODUCT_OTHER = "agent"
"""The product of an MCP tool the table does not name, such as a browser action or a data API."""

BAY_PAGE_FIELD = "page_text"
"""Where an MCP browser tool's page text rides in the results check, as one result of its own."""
BAY_LIST_FIELDS = ("results", "documents", BAY_PAGE_FIELD)
"""The fields whose items Bay checks one by one: a denied one is dropped."""
BAY_COUNTS = {"results": "result_count", "documents": "document_count"}
"""The count an MCP result shows of each list, lowered by the items Bay denied."""
BAY_NOT_SENT = ("decision",)
"""The routing record: not what the agent reads."""
BAY_REST_ID = "rest"
"""The id of the one result that carries every other field."""
BAY_RESULT_TEXT = ("url", "title", "description", "content")

BAY_ALLOW = "allow"
BAY_DENY = "deny"
BAY_NO_REASON = "no reason given"
BAY_REASONS = ("reason", "failOpenReason")
BAY_NO_DECISION = "no decision in its answer"
BAY_NO_ANSWER = "no whole answer in time"

MSG_BAY_BOTH = "Set both BAY_URL and BAY_API_KEY to check calls with Bay, or neither."
MSG_BAY_URL = "BAY_URL must be an https URL (plain http only to localhost) with no query or fragment."
MSG_BAY_KEY = "BAY_API_KEY must be a string of visible ASCII characters."
MSG_BAY_REFUSED = "Bay refused the check (HTTP {status}). Check BAY_URL, BAY_API_KEY and the setup in Bay's console."
MSG_BAY_PAGE_REMOVED = "The page text was removed by your organization's Bay policy."
MSG_BAY_BLOCKED = "Blocked by your organization's Bay policy: {reason}. Don't retry or reword; tell the user."
MSG_BAY_REMOVED = "Removed by your organization's Bay policy: {reason}"
LOG_BAY_REMOVED = "Bay's policy removed %s: %s"
LOG_BAY_FAIL_OPEN = "Bay did not decide, so the call goes through: %s"
