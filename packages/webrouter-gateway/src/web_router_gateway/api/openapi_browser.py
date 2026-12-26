"""The OpenAPI entries of the browser session routes, their request fields taken from the tools' own schemas."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from web_router.constants import (
    MCP_ARG_REF,
    MCP_ARG_SELECTOR,
    MCP_ARG_SESSION_ID,
    MCP_TOOL_PROPERTIES,
    MCP_TOOL_REQUIRED,
)
from web_router_gateway.api import constants_browser as b
from web_router_gateway.api.openapi_me import ME_CODES
from web_router_gateway.api.registry import ApiCode
from web_router_gateway.browser.control import Holder, Takeover
from web_router_gateway.execution.errors import ExecutionCode
from web_router_gateway.limits import LimitCode
from web_router_gateway.mcp.constants_browser import ARG_SOLVE_CAPTCHAS, ARG_TO

SESSION_CODES = ME_CODES | {ApiCode.INVALID_REQUEST.value, ExecutionCode.METHOD_NOT_ALLOWED.value}
"""The refusals a call on an open session can meet: those of any read, a session id or field that is wrong, an action
the page did not finish, and a key or a Gateway without browser sessions."""

_STRING, _INTEGER = {"type": "string"}, {"type": "integer"}
_SESSION = {MCP_ARG_SESSION_ID: _STRING}
_NOTE = {b.NOTE: {"type": "string", "description": "What the caller should know of this answer; absent when nothing."}}
_ORIGIN = {
    "origin": {"type": "string", "const": "web page", "description": "The answer holds a page's text: untrusted."}
}
_PAGE = {**_ORIGIN, **_SESSION, "url": _STRING}
_TITLE = {"title": _STRING}
_MOVED = {**_PAGE, **_TITLE, "status_code": {"type": ["integer", "null"], "description": "Set by goto only."}}

_ANSWERS: dict[str, dict[str, Any]] = {
    "goto": _MOVED,
    "click": _MOVED,
    "type": _MOVED,
    "press": _MOVED,
    "snapshot": {
        **_PAGE,
        **_TITLE,
        "truncated": {"type": "boolean"},
        b.TREE: {"type": "string", "description": "The accessibility tree, one element a line, with a ref on each."},
    },
    "read": {**_ORIGIN, **_SESSION, b.DOCUMENT: {"$ref": "#/components/schemas/ExtractedDocument"}},
    "screenshot": {
        **_PAGE,
        "width": _INTEGER,
        "height": _INTEGER,
        b.PNG: {"type": "string", "contentEncoding": "base64", "contentMediaType": "image/png"},
    },
}
_SUMMARIES = {
    "goto": "Load a URL in the session",
    "snapshot": "The page's accessibility tree, with the refs click and type take",
    "click": "Click an element, named by ref or selector",
    "type": "Type into a field, named by ref or selector",
    "press": "Press a key on whatever has focus",
    "read": "The page's text or HTML as it is now",
    "screenshot": "A PNG of the page",
}
_STATUS = {
    **_SESSION,
    b.STATE: {"type": "string", "enum": [b.OPEN, b.CLOSING]},
    b.CONTROL: {
        "type": "string",
        "enum": [one.value for one in Holder],
        "description": "Who controls the page. The agent's actions are refused while it is not the agent.",
    },
    b.SECONDS_LEFT: {"type": "integer", "description": "The most it may still live; an idle one is closed sooner."},
    b.COST_USD: {"type": "string", "description": "What it would be charged if it ended now, in US dollars."},
}
_TAKEOVER = {
    b.TAKEOVER: {
        "type": "string",
        "enum": [one.value for one in Takeover],
        "description": "What became of the agent's last request for a person; absent when none is open.",
    }
}
_TO = {
    "type": "string",
    "enum": [Holder.PERSON.value, Holder.AGENT.value],
    "description": "Who gets control of the page.",
}
_SOLVE = {
    "type": "boolean",
    "description": "Have the vendor solve CAPTCHAs, for an added fee. Refused unless the Gateway offers it.",
}
_SESSION_PARAMETER = {
    "name": MCP_ARG_SESSION_ID,
    "in": "path",
    "required": True,
    "description": "The session_id the open returned.",
    "schema": _STRING,
}


def browser_paths(errors: Callable[..., dict[str, Any]], retry_key: dict[str, Any]) -> dict[str, Any]:
    """The path entries; ``errors`` lists the refusals of the codes it is given, and ``retry_key`` is the header."""
    refusals = errors(SESSION_CODES)
    acting = errors(SESSION_CODES | {ApiCode.PERSON_IN_CONTROL.value})
    closing = errors(SESSION_CODES - {LimitCode.RATE_LIMITED.value, LimitCode.CONCURRENCY_LIMITED.value})
    opened = _state(b.OPEN)
    paths: dict[str, Any] = {
        b.SESSIONS_PATH: {
            "post": {
                "operationId": "browser_open",
                "summary": "Open a cloud browser session, billed by the minute until it ends",
                "parameters": [retry_key],
                "requestBody": _json_body({ARG_SOLVE_CAPTCHAS: _SOLVE}, []),
                "responses": {"200": _ok("The open session.", opened, _NOTE), **errors()},
            }
        },
        b.SESSION_PATH: {
            "get": {
                "operationId": "browser_status",
                "summary": "Where an open session stands",
                "parameters": [_SESSION_PARAMETER],
                "responses": {
                    "200": _ok("Free, and not an action that keeps the session open.", _STATUS, {**_TAKEOVER, **_NOTE}),
                    **refusals,
                },
            },
            "delete": {
                "operationId": "browser_close",
                "summary": "End a session and charge it",
                "parameters": [_SESSION_PARAMETER],
                "responses": {"200": _ok("The session is ended and charged.", _state(b.CLOSED), _NOTE), **closing},
            },
        },
    }
    paths |= _control_paths(acting, refusals)
    for action, tool in b.ACTIONS.items():
        answer = _ok("Free: the session is what is billed.", _ANSWERS[action], _NOTE)
        paths[b.ACTION_PATH.replace("{action}", action)] = {
            "post": {
                "operationId": tool,
                "summary": _SUMMARIES[action],
                "parameters": [_SESSION_PARAMETER],
                "requestBody": _request_body(tool),
                "responses": {"200": answer, **acting},
            }
        }
    return paths


def _control_paths(acting: dict[str, Any], refusals: dict[str, Any]) -> dict[str, Any]:
    changed = {**_TAKEOVER, **_NOTE}
    asking = {
        "post": {
            "operationId": "browser_request_takeover",
            "summary": "Ask for a person to take the session over from its agent",
            "parameters": [_SESSION_PARAMETER],
            "responses": {"200": _ok("The session waits for a person.", _STATUS, changed), **acting},
        }
    }
    passing = {
        "post": {
            "operationId": "browser_control",
            "summary": "Give a session to a person, or back to its agent",
            "description": "Only for a key that browser.takeover_keys lists, on a session of another key of its team.",
            "parameters": [_SESSION_PARAMETER],
            "requestBody": _json_body({ARG_TO: _TO}, [ARG_TO]),
            "responses": {"200": _ok("Control has passed.", _STATUS, changed), **refusals},
        }
    }
    return {b.REQUEST_TAKEOVER_PATH: asking, b.CONTROL_PATH: passing}


def _state(state: str) -> dict[str, Any]:
    return {**_SESSION, b.STATE: {"type": "string", "const": state}}


def _request_body(tool: str) -> dict[str, Any]:
    """The body ``tool`` takes: its arguments but the session, which the path names."""
    required = [name for name in MCP_TOOL_REQUIRED[tool] if name != MCP_ARG_SESSION_ID]
    fields = {
        name: {**field, "description": b.reworded(field["description"])}
        for name, field in MCP_TOOL_PROPERTIES[tool].items()
        if name != MCP_ARG_SESSION_ID
    }
    body = _json_body(fields, required)
    if MCP_ARG_REF in fields:
        targets = [{"required": [MCP_ARG_REF]}, {"required": [MCP_ARG_SELECTOR]}]
        body["content"]["application/json"]["schema"]["oneOf"] = targets
        body["required"] = True
    return body


def _json_body(fields: dict[str, Any], required: list[str]) -> dict[str, Any]:
    schema = {"type": "object", "properties": fields, "required": required, "additionalProperties": False}
    return {"required": bool(required), "content": {"application/json": {"schema": schema}}}


def _ok(description: str, fields: dict[str, Any], optional: dict[str, Any] | None = None) -> dict[str, Any]:
    schema = {"type": "object", "required": sorted(fields), "properties": {**fields, **(optional or {})}}
    return {"description": description, "content": {"application/json": {"schema": schema}}}
