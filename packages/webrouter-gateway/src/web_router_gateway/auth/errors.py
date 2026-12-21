"""Why a request was refused before it reached any provider: an HTTP status, a stable code, a safe message."""

from __future__ import annotations

from enum import StrEnum


class AuthCode(StrEnum):
    INVALID_KEY = "invalid_key"
    KEY_EXPIRED = "key_expired"
    KEY_DISABLED = "key_disabled"
    NOT_READY = "not_ready"


STATUS = {
    AuthCode.INVALID_KEY: 401,
    AuthCode.KEY_EXPIRED: 401,
    AuthCode.KEY_DISABLED: 401,
    AuthCode.NOT_READY: 503,
}
# One message per code, fixed here: nothing the caller sent, and no part of a key, is ever echoed back.
MESSAGES = {
    AuthCode.INVALID_KEY: "send a valid key for this listener as Authorization: Bearer <key>",
    AuthCode.KEY_EXPIRED: "this key has expired; ask an administrator for a new one",
    AuthCode.KEY_DISABLED: "this key is disabled; ask an administrator to re-enable it",
    AuthCode.NOT_READY: "the key store cannot be read right now; retry shortly",
}


class AuthError(Exception):
    """A refusal whose message is safe to return and to log."""

    def __init__(self, code: AuthCode) -> None:
        super().__init__(MESSAGES[code])
        self.code = code
        self.status = STATUS[code]
        self.message = MESSAGES[code]
