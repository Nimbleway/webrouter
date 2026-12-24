"""Constants for calling a WebRouter Gateway over its REST API."""

from __future__ import annotations

from typing import Final

GATEWAY_PATH: Final = "/v1/{method}"
GATEWAY_URL_NAME: Final = "The Gateway's url"
"""What a refused URL's message calls it."""

GATEWAY_TIMEOUT_S: Final = 600.0
"""How long a call with no ``timeout`` waits. Long, because giving up early can pay for an answer nobody reads."""
GATEWAY_CONNECT_TIMEOUT_S: Final = 10.0

GATEWAY_REQUEST_ID_HEADER: Final = "X-WebRouter-Request-Id"

GATEWAY_PROVIDER_ERROR: Final = "provider_error"
"""The Gateway's own code for a call every vendor it tried failed."""
GATEWAY_UNREACHABLE: Final = "unreachable"
GATEWAY_CONNECTION_LOST: Final = "connection_lost"
GATEWAY_UNREADABLE: Final = "unreadable_answer"

EXTRA_FIELD_ERROR: Final = "extra_forbidden"
"""The pydantic error type of a field a model does not have."""

MSG_GATEWAY_NO_URL: Final = "Calling a Gateway needs its url."
MSG_GATEWAY_KEY: Final = "The Gateway's api_key must be a non-empty string of visible ASCII characters."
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
