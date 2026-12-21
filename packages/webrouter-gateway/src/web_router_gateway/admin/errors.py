"""Why an admin operation was refused: an HTTP status, a stable code, and a message the CLI prints as is."""

from __future__ import annotations

from enum import StrEnum


class AdminCode(StrEnum):
    KEY_NOT_FOUND = "key_not_found"
    NAME_TAKEN = "name_taken"
    INVALID_REQUEST = "invalid_request"
    ADMIN_KEY_EXISTS = "admin_key_exists"
    BODY_TOO_LARGE = "body_too_large"


STATUS = {
    AdminCode.KEY_NOT_FOUND: 404,
    AdminCode.NAME_TAKEN: 409,
    AdminCode.INVALID_REQUEST: 422,
    AdminCode.ADMIN_KEY_EXISTS: 409,
    AdminCode.BODY_TOO_LARGE: 413,
}


class AdminError(Exception):
    def __init__(self, code: AdminCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.status = STATUS[code]
        self.message = message
