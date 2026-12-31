"""The OpenAPI entries for ``/v1/me/keys``, where a team member manages their own keys with a member credential."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from web_router_gateway.admin.keys import NAME_PATTERN
from web_router_gateway.api.me_keys import ME_KEY_PATH, ME_KEYS_PATH
from web_router_gateway.api.openapi_me import BUDGET_FIELDS, object_of

MEMBER_SCHEME = "memberCredential"
_STRING = {"type": "string"}
_NAME = {
    **_STRING,
    "pattern": f"^{NAME_PATTERN.pattern}$",
    "description": "Unique in the team, deleted keys included.",
}
_KEY_FIELDS = {"kid": _STRING, "name": _STRING}
_READ_CODES = frozenset(
    {
        *("invalid_key", "key_expired", "key_disabled", "not_ready", "rate_limited", "concurrency_limited"),
        *("internal_error", "gateway_stopping"),
    }
)
# Only these routes answer with these codes.
MEMBER_CODES = frozenset({"name_taken", "key_limit_reached", "team_not_found", "key_not_found"})
_CREATE_CODES = _READ_CODES | {"invalid_request"} | (MEMBER_CODES - {"key_not_found"})
_DELETE_CODES = _READ_CODES | {"invalid_request", "key_not_found"}

MEMBER_SCHEMAS = {
    "NewMemberKey": object_of(
        {"key": {**_STRING, "description": "The virtual key itself: shown here once and never again."}, **_KEY_FIELDS}
    ),
    "MemberKeys": object_of(
        {
            "keys": {"type": "array", "items": object_of(_KEY_FIELDS), "description": "The enabled keys you made."},
            "max_keys": {"type": "integer", "description": "How many enabled keys you may hold."},
            "expires_at": {**_STRING, "format": "date-time", "description": "When the member credential expires."},
            "budget": {**object_of(BUDGET_FIELDS), "description": "The hard budget every key you made shares."},
        }
    ),
}


def member_paths(errors: Callable[[frozenset[str]], dict[str, Any]]) -> dict[str, Any]:
    """The path entries; ``errors`` gives the error responses for a set of codes."""
    name = {"name": "name", "in": "path", "required": True, "schema": _NAME}
    body = {"required": True, "content": {"application/json": {"schema": object_of({"name": _NAME})}}}
    return {
        ME_KEYS_PATH: {
            "get": _operation("my_keys", "The keys you made", {"200": _answer("MemberKeys")}, errors(_READ_CODES)),
            "post": {
                **_operation("make_my_key", "Make a key", {"201": _answer("NewMemberKey")}, errors(_CREATE_CODES)),
                "requestBody": body,
            },
        },
        ME_KEY_PATH: {
            "delete": {
                **_operation(
                    "delete_my_key", "Disable a key you made", {"204": {"description": "Done."}}, errors(_DELETE_CODES)
                ),
                "parameters": [name],
            }
        },
    }


def _operation(name: str, summary: str, done: dict[str, Any], errors: dict[str, Any]) -> dict[str, Any]:
    security: list[dict[str, list[str]]] = [{MEMBER_SCHEME: []}]
    return {"operationId": name, "summary": summary, "security": security, "responses": {**done, **errors}}


def _answer(schema: str) -> dict[str, Any]:
    content = {"application/json": {"schema": {"$ref": f"#/components/schemas/{schema}"}}}
    return {"description": "The holder's own keys alone.", "content": content}
