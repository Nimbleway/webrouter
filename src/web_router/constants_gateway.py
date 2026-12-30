"""Constants for calling a WebRouter Gateway over its REST API."""

from __future__ import annotations

from typing import Final

GATEWAY_PATH: Final = "/v1/{method}"
GATEWAY_URL_NAME: Final = "The Gateway's url"
"""What a refused URL's message calls it."""

GATEWAY_TIMEOUT_S: Final = 600.0
"""How long a call with no ``timeout`` waits. Long, because giving up early can pay for an answer nobody reads."""
GATEWAY_CONNECT_TIMEOUT_S: Final = 10.0

GATEWAY_VENDOR_FIELD: Final = "vendor"
"""What a request and an answer call the backend, which the library's models call ``provider``."""
GATEWAY_REQUEST_ID_HEADER: Final = "X-WebRouter-Request-Id"
GATEWAY_RETRY_KEY_HEADER: Final = "Idempotency-Key"
RETRY_KEY: Final = "idempotency_key"
"""The argument whose value a call sends in that header."""

GATEWAY_VENDOR_ERROR: Final = "vendor_error"
"""The Gateway's own code for a call every vendor it tried failed."""
GATEWAY_UNREACHABLE: Final = "unreachable"
GATEWAY_CONNECTION_LOST: Final = "connection_lost"
GATEWAY_UNREADABLE: Final = "unreadable_answer"

EXTRA_FIELD_ERROR: Final = "extra_forbidden"
"""The pydantic error type of a field a model does not have."""

MSG_GATEWAY_NO_URL: Final = "Calling a Gateway needs its url."
MSG_GATEWAY_KEY: Final = "The Gateway's api_key must be a non-empty string of visible ASCII characters."
MSG_GATEWAY_RETRY_KEY: Final = "must be a non-empty string of visible ASCII characters, with no space"
MSG_RETRY_KEY_NEEDS_GATEWAY: Final = (
    "idempotency_key needs a router in Gateway mode (gateway_url=), on search, extract, answer or live_data. A direct "
    "call has nothing that remembers the key, so repeating it can be billed again."
)
MSG_GATEWAY_MAY_BILL: Final = " The Gateway may still finish the call and bill it."
MSG_GATEWAY_MAY_HAVE_BILLED: Final = " The call may have been billed."
MSG_GATEWAY_REQUEST_ID: Final = " (request {request_id})"
MSG_GATEWAY_UNREACHABLE: Final = (
    "Could not connect to the Gateway ({kind}); nothing was sent. Check the url, and set SSL_CERT_FILE if the "
    "Gateway's certificate comes from a private authority."
)
MSG_GATEWAY_CONNECTION_LOST: Final = "The connection to the Gateway failed during the call ({kind})."
MSG_GATEWAY_NOT_AN_ERROR_BODY: Final = (
    "HTTP {status}, and not from a Gateway: check the url, and any proxy in front of it."
)
MSG_GATEWAY_UNREADABLE: Final = (
    "The Gateway answered, but this version of web-router cannot read the answer; the two may be of different versions."
)

_WEB_OPTIONS = {"include_domains", "exclude_domains", "country", "locale", "recency", "safe_search"}
_SESSION_OPTIONS = {
    "proxy_country",
    "stealth",
    "profile",
    "persist_profile",
    "idle_timeout",
    "viewport",
    "headless",
    "solve_captchas",
}
GATEWAY_ACCEPTS: Final[dict[str, set[str]]] = {
    "search": {"query", "provider", "vendor", "timeout", "max_results", "search_depth", "effort", "index", RETRY_KEY}
    | _WEB_OPTIONS,
    "extract": {"urls", "provider", "vendor", "timeout", "format", RETRY_KEY},
    "answer": {"query", "provider", "vendor", "timeout", RETRY_KEY} | _WEB_OPTIONS,
    "live_data": {"source", "inputs", "provider", "vendor", "format", RETRY_KEY},
    "open_browser": {"provider", "vendor", "timeout", "provider_options", "vendor_options"} | _SESSION_OPTIONS,
}
"""The router methods Gateway mode serves, with the arguments each may set. Every other one is refused."""
GOAL_METHODS: Final = {"search", "extract", "answer"}
"""Those a direct router takes ``optimize_for`` on; no Gateway does."""
GATEWAY_MODE_NAMES: Final = {*GATEWAY_ACCEPTS} | {"default_provider", "close", "aclose"}
"""The public names a router in Gateway mode has."""
GATEWAY_MODE_OPTIONS: Final = {"provider", "gateway_url", "api_key"}
"""The constructor options a router in Gateway mode takes."""

PROVIDER_OBJECT: Final = "a backend object"
"""What a refusal calls a vendor that is no name: it would run here."""
SHARED_BUDGET_BLOCK: Final = "a SharedBudget block"
ATTEMPT_HOOKS_BLOCK: Final = "attempt_hooks"
MSG_GATEWAY_BOTH: Final = (
    "gateway_url and api_key go together: pass both to call a Gateway, or neither. api_key is the Gateway's key; "
    "a vendor's key goes in provider_config or in the vendor's environment variable."
)
MSG_GATEWAY_SUBCLASS: Final = (
    "Gateway mode is for WebRouter and AsyncWebRouter themselves: a method {name} adds could run locally."
)
MSG_GATEWAY_REFUSED: Final = "Gateway mode does not support {names}; use a router without gateway_url for that."
MSG_GATEWAY_LOCAL_BROWSER: Final = (
    "In Gateway mode open_browser() opens a browser on this machine only: pass vendor='local', not {provider!r}."
)
MSG_GATEWAY_PROVIDER_NAME: Final = (
    "A Gateway cannot serve {method}() with vendor={provider!r}: name one vendor, alone or as vendor:mode, or 'auto'."
)
MSG_GATEWAY_LIVE_DATA_NAME: Final = (
    "A Gateway cannot serve live_data() with vendor={provider!r}: name the source's vendor, without a mode."
)
MSG_GATEWAY_LIVE_DATA_PROVIDER: Final = "Name the vendor whose source {source!r} is, with vendor=."
