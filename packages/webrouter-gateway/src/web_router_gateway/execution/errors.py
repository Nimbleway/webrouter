"""Why the Gateway did not serve a paid call: an HTTP status, a stable code, a fixed message and headers.

A message never quotes a value the request sent and never names a backend, so a key learns nothing about backends
outside its grant; it may name the request's fields.
"""

from __future__ import annotations

from enum import StrEnum


class ExecutionCode(StrEnum):
    KEY_NOT_ALLOWED = "key_not_allowed"
    METHOD_NOT_ALLOWED = "method_not_allowed"
    VENDOR_NOT_ALLOWED = "vendor_not_allowed"
    UNPRICED_DENIED = "unpriced_denied"
    BUDGET_EXCEEDED = "budget_exceeded"
    COST_CAP_EXCEEDED = "cost_cap_exceeded"
    BUDGET_TEMPORARILY_RESERVED = "budget_temporarily_reserved"
    DUPLICATE_REQUEST_ID = "duplicate_request_id"
    BUDGET_STORE_UNAVAILABLE = "budget_store_unavailable"
    CREDENTIALS_UNAVAILABLE = "credentials_unavailable"
    PROFILE_NOT_ALLOWED = "profile_not_allowed"
    ROUTING_UNAVAILABLE = "routing_unavailable"
    GATEWAY_BUSY = "gateway_busy"
    PROVIDER_ERROR = "provider_error"
    SETTLEMENT_UNAVAILABLE = "settlement_unavailable"


STATUS = {
    ExecutionCode.KEY_NOT_ALLOWED: 403,
    ExecutionCode.METHOD_NOT_ALLOWED: 403,
    ExecutionCode.VENDOR_NOT_ALLOWED: 403,
    ExecutionCode.UNPRICED_DENIED: 422,
    ExecutionCode.BUDGET_EXCEEDED: 402,
    ExecutionCode.COST_CAP_EXCEEDED: 402,
    ExecutionCode.BUDGET_TEMPORARILY_RESERVED: 429,
    ExecutionCode.DUPLICATE_REQUEST_ID: 409,
    ExecutionCode.BUDGET_STORE_UNAVAILABLE: 503,
    ExecutionCode.CREDENTIALS_UNAVAILABLE: 503,
    ExecutionCode.PROFILE_NOT_ALLOWED: 403,
    ExecutionCode.ROUTING_UNAVAILABLE: 503,
    ExecutionCode.GATEWAY_BUSY: 503,
    ExecutionCode.PROVIDER_ERROR: 502,
    ExecutionCode.SETTLEMENT_UNAVAILABLE: 503,
}
MESSAGES = {
    ExecutionCode.KEY_NOT_ALLOWED: "this key cannot make data-plane calls",
    ExecutionCode.METHOD_NOT_ALLOWED: "this key may not call this method",
    ExecutionCode.VENDOR_NOT_ALLOWED: "this key may not call the named provider; name another, or see GET /v1/me",
    ExecutionCode.UNPRICED_DENIED: "a provider this call could reach has no known price, and policy denies it",
    ExecutionCode.BUDGET_EXCEEDED: "the budget this call draws on is spent; nothing was sent",
    ExecutionCode.COST_CAP_EXCEEDED: "the call costs more than this key's per-call cap; nothing was sent",
    ExecutionCode.BUDGET_TEMPORARILY_RESERVED: "other calls hold this budget's room; nothing was sent, retry shortly",
    ExecutionCode.DUPLICATE_REQUEST_ID: "a call with this request ID already holds budget; nothing new was sent",
    ExecutionCode.BUDGET_STORE_UNAVAILABLE: "the budget store cannot be reached; nothing was sent, retry shortly",
    ExecutionCode.CREDENTIALS_UNAVAILABLE: "provider credentials cannot be read; nothing was sent",
    ExecutionCode.PROFILE_NOT_ALLOWED: "this key may not use the named routing_profile; leave it out or name another",
    ExecutionCode.ROUTING_UNAVAILABLE: "this call's routing profile cannot run under gateway.yaml; nothing was sent",
    ExecutionCode.GATEWAY_BUSY: "the Gateway cannot take this call now; nothing was sent, retry shortly",
    ExecutionCode.PROVIDER_ERROR: "every provider this key may use failed",
    ExecutionCode.SETTLEMENT_UNAVAILABLE: "the call ran but its spend could not be recorded; it is not run again",
}
MSG_CHANGE_FIELDS = "; leave out or change one or more of: {fields}"
# Codes a client may wait out and send again.
RETRYABLE = frozenset(
    {
        ExecutionCode.BUDGET_TEMPORARILY_RESERVED,
        ExecutionCode.BUDGET_STORE_UNAVAILABLE,
        ExecutionCode.GATEWAY_BUSY,
    }
)


class ExecutionError(Exception):
    """A paid call the Gateway refused or could not finish; ``headers`` carries Retry-After when one applies."""

    def __init__(self, code: ExecutionCode, *, retry_after: int | None = None) -> None:
        super().__init__(MESSAGES[code])
        self.code = code
        self.status = STATUS[code]
        self.message = MESSAGES[code]
        self.retryable = code in RETRYABLE
        self.fields: tuple[str, ...] = ()
        """The options that got the call refused, when it could run without them."""
        self.headers: dict[str, str] = {} if retry_after is None else {"Retry-After": str(retry_after)}

    def blame(self, fields: tuple[str, ...]) -> None:
        """Say which of the call's options to change, if any would help."""
        self.fields = fields
        if fields:
            self.message += MSG_CHANGE_FIELDS.format(fields=", ".join(fields))

    def after_sending(self, billed: str = "earlier attempts were sent and billed, no more were") -> ExecutionError:
        """This refusal for a call already billed for what it sent, ``billed`` saying what: a retry would pay again.

        So it is reworded and no longer retryable: its answer carries no Retry-After and no ``details.retryable``.
        """
        self.message = f"{self.message.split(';')[0]}; {billed}"
        self.retryable = False
        return self
