"""The one error the Gateway's configuration raises, and the error body every refusal sends.

Messages are safe to print and never hold a secret.
"""

from __future__ import annotations

REQUEST_ID_HEADER = b"x-webrouter-request-id"  # carries the same id as the body's ``request_id``
NO_STORE = (b"cache-control", b"no-store")  # an error, like any answer to a keyed call, is never cached
NO_STORE_HEADERS = {NO_STORE[0].decode(): NO_STORE[1].decode()}  # the same header for a Starlette response


def error_body(code: str, message: str, request_id: str, details: dict[str, object] | None = None) -> dict[str, object]:
    """The JSON every refusal sends; ``request_id`` also goes out in :data:`REQUEST_ID_HEADER`."""
    return {"error": {"code": code, "message": message, "request_id": request_id, "details": details or {}}}


class GatewayConfigError(Exception):
    """gateway.yaml, the environment or a secret reference is wrong; the message says where and why."""


def read_error_reason(exc: OSError | UnicodeDecodeError) -> str:
    """Why a file could not be read, without its contents: the OS reason, else the kind of error."""
    return exc.strerror if isinstance(exc, OSError) and exc.strerror else type(exc).__name__
