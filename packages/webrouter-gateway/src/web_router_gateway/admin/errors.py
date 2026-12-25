"""Why an admin operation was refused: an HTTP status, a stable code, and a message the CLI prints as is."""

from __future__ import annotations

from enum import StrEnum


class AdminCode(StrEnum):
    KEY_NOT_FOUND = "key_not_found"
    NAME_TAKEN = "name_taken"
    INVALID_REQUEST = "invalid_request"
    ADMIN_KEY_EXISTS = "admin_key_exists"
    BODY_TOO_LARGE = "body_too_large"
    TEAM_NOT_FOUND = "team_not_found"
    TEAM_LOCKED = "team_locked"
    TEAM_IN_USE = "team_in_use"
    SERVICE_ACCOUNT_NOT_FOUND = "service_account_not_found"
    KEY_HELD_BY_ACCOUNT = "key_held_by_account"
    KEY_LIMIT_REACHED = "key_limit_reached"
    KEY_MADE_BY_MEMBER = "key_made_by_member"


STATUS = {
    AdminCode.KEY_NOT_FOUND: 404,
    AdminCode.NAME_TAKEN: 409,
    AdminCode.INVALID_REQUEST: 422,
    AdminCode.ADMIN_KEY_EXISTS: 409,
    AdminCode.BODY_TOO_LARGE: 413,
    AdminCode.TEAM_NOT_FOUND: 404,
    AdminCode.TEAM_LOCKED: 409,
    AdminCode.TEAM_IN_USE: 409,
    AdminCode.SERVICE_ACCOUNT_NOT_FOUND: 404,
    AdminCode.KEY_HELD_BY_ACCOUNT: 409,
    AdminCode.KEY_LIMIT_REACHED: 409,
    AdminCode.KEY_MADE_BY_MEMBER: 409,
}


class AdminError(Exception):
    def __init__(self, code: AdminCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.status = STATUS[code]
        self.message = message
