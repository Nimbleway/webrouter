"""The OpenAPI entry for ``GET /v1/me``: the calling key's identity, what it may call, and its budgets."""

from __future__ import annotations

from typing import Any

from web_router_gateway.api.me import ME_PATH

ME_CODES = frozenset(
    {
        *("invalid_key", "key_expired", "key_disabled", "ip_not_allowed", "not_ready", "key_not_allowed"),
        *("rate_limited", "concurrency_limited", "credentials_unavailable", "internal_error", "gateway_stopping"),
    }
)
"""The refusals a read of the caller's own key can meet: a key turned away or not yet checkable, one over its rate
limits, a grant a call would fail to read too (a team without credentials), a store that failed the read, and a stop
that cut the read off."""

NULLABLE_STRING = {"type": ["string", "null"]}
_STRING, _MAYBE_STRING, _MAYBE_INTEGER = {"type": "string"}, NULLABLE_STRING, {"type": ["integer", "null"]}
BUDGET_FIELDS = {
    "period": _STRING,
    "hard": {"type": "boolean", "description": "Whether the budget refuses a call that would pass it."},
    "limit_micros": {"type": "integer"},
    "limit_usd": _STRING,
    "period_start": _STRING,
    "window_open": {"type": "boolean", "description": "Whether a call has opened this period's window yet."},
    "window_limit_micros": {"type": "integer", "description": "The limit this period runs under."},
    "window_hard": {"type": "boolean"},
    "spent_micros": {"type": "integer"},
    "spent_usd": _STRING,
    "reserved_micros": {"type": "integer", "description": "Held for calls still running."},
    "overage_micros": {"type": "integer"},
    "remaining_micros": {"type": "integer"},
    "remaining_usd": _STRING,
}
_KEY_FIELDS = {"kid": _STRING, "name": _MAYBE_STRING, "team": _STRING, "owner": _MAYBE_STRING}
_CAPABILITY_FIELDS = {
    "methods": {"type": "array", "items": _STRING, "description": "The calls this key may make."},
    "backends": {
        "type": ["array", "null"],
        "items": _STRING,
        "description": "The backends this key may use; null when it is not narrowed to some. Null does not say every"
        " backend is set up: one with no credential still answers 422 no_backend_configured.",
    },
    "max_cost_per_call_micros": _MAYBE_INTEGER,
    "max_cost_per_call_usd": _MAYBE_STRING,
    "unpriced": {"type": "string", "description": "What a call to a backend without a known price does."},
}


def object_of(properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "required": sorted(properties), "properties": properties}


ME_SCHEMA = object_of(
    {
        "key": object_of(_KEY_FIELDS),
        "capabilities": object_of(_CAPABILITY_FIELDS),
        "budgets": {
            "type": "array",
            "items": object_of(BUDGET_FIELDS),
            "description": "The key's own budgets. A call is also held against its team's budgets, and against its"
            " member's when a member made the key, so it can be refused while these show room.",
        },
        "team_budget_used_up": {
            "type": ["boolean", "null"],
            "description": "Whether a budget of the key's team refuses every call this period; null when the team"
            " has none. False does not mean the next call fits: one estimated above what the team has left is"
            " refused too.",
        },
        "member_budget_used_up": {
            "type": ["boolean", "null"],
            "description": "Whether the budget shared by the keys of the member who made this one refuses every call"
            " this period; null when no member made it. False does not mean the next call fits, as for the team.",
        },
    }
)


def me_paths(errors: dict[str, Any]) -> dict[str, Any]:
    """The path entry, with ``errors`` as its error responses."""
    ok = {
        "description": "The calling key alone: never another key or team, and never a credential.",
        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Me"}}},
    }
    operation = {"operationId": "me", "summary": "The calling key, its permissions and its budgets"}
    return {ME_PATH: {"get": {**operation, "responses": {"200": ok, **errors}}}}
