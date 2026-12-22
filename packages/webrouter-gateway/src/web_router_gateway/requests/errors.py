"""Why a retried paid call was not dispatched: an HTTP status, a stable code, a fixed message and details.

The body has the Gateway's error shape, ``{"error": {"code", "message", "request_id", "details"}}``.
The message never quotes the request or its retry key.
"""

from __future__ import annotations

from enum import StrEnum

STATUS_PATH = "/v1/requests/{request_id}"
RETRY_AFTER_SECONDS = 1


class ClaimCode(StrEnum):
    INVALID_REQUEST = "invalid_request"
    NOT_FOUND = "request_not_found"
    IN_PROGRESS = "request_in_progress"
    ALREADY_COMPLETED = "already_completed"
    OUTCOME_UNCERTAIN = "outcome_uncertain"
    CONFLICT = "idempotency_conflict"
    STORE_UNAVAILABLE = "idempotency_store_unavailable"


STATUS = {
    ClaimCode.INVALID_REQUEST: 400,
    ClaimCode.NOT_FOUND: 404,
    ClaimCode.IN_PROGRESS: 409,
    ClaimCode.ALREADY_COMPLETED: 409,
    ClaimCode.OUTCOME_UNCERTAIN: 409,
    ClaimCode.CONFLICT: 422,
    ClaimCode.STORE_UNAVAILABLE: 503,
}
MESSAGES = {
    ClaimCode.INVALID_REQUEST: (
        "Idempotency-Key must be 1 to 255 visible ASCII characters, and the body plain JSON without NaN"
    ),
    ClaimCode.NOT_FOUND: "no request with this ID belongs to this key",
    ClaimCode.IN_PROGRESS: "a request with this Idempotency-Key is still running; retry after it finishes",
    ClaimCode.ALREADY_COMPLETED: "a request with this Idempotency-Key already completed; read its status",
    ClaimCode.OUTCOME_UNCERTAIN: (
        "a request with this Idempotency-Key may have reached the provider and its outcome is unknown; "
        "it is not run again"
    ),
    ClaimCode.CONFLICT: "this Idempotency-Key was used with different inputs; use a new key for a new request",
    ClaimCode.STORE_UNAVAILABLE: "retry claims cannot be checked right now; nothing was sent, retry shortly",
}
# Codes a client may wait out and retry with the same key.
RETRY_AFTER = frozenset({ClaimCode.IN_PROGRESS, ClaimCode.STORE_UNAVAILABLE})
# What a refusal marked final says instead, since waiting will not change it.
FINAL_MESSAGES = {
    ClaimCode.STORE_UNAVAILABLE: (
        "the inputs first sent with this Idempotency-Key can no longer be checked; nothing was sent, "
        "and retrying with this key will not succeed"
    ),
}

# A status read asks about a call that may already have run, so its outage says nothing about sending.
READ_UNAVAILABLE = "request status cannot be read right now; retry shortly"


class NotSent(Exception):
    """Raised from a paid call that failed before it reached any provider, so its retry key is released."""


class ClaimError(Exception):
    """A refusal before dispatch. ``original_id`` names the request that holds the retry key."""

    def __init__(self, code: ClaimCode, original_id: str | None = None, *, retryable: bool = True) -> None:
        self.message = MESSAGES[code] if retryable else FINAL_MESSAGES.get(code, MESSAGES[code])
        super().__init__(self.message)
        self.code = code
        self.retryable = retryable
        self.status = STATUS[code]
        self.original_id = original_id

    def body(self, request_id: str) -> dict[str, object]:
        details: dict[str, object] = {}
        if self.original_id is not None:
            details["original_request_id"] = self.original_id
            details["status_url"] = STATUS_PATH.format(request_id=self.original_id)
        error = {"code": self.code.value, "message": self.message, "request_id": request_id, "details": details}
        return {"error": error}

    def headers(self) -> list[tuple[bytes, bytes]]:
        if self.retryable and self.code in RETRY_AFTER:
            return [(b"retry-after", str(RETRY_AFTER_SECONDS).encode())]
        return []
