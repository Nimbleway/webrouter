"""The OpenAPI entries for who controls a browser session, and the parts the other session routes share with them."""

from __future__ import annotations

from typing import Any

from web_router.constants import MCP_ARG_SESSION_ID
from web_router_gateway.api import constants_browser as b
from web_router_gateway.browser.control import Holder, Takeover
from web_router_gateway.mcp.constants_browser import ARG_TO

STRING, INTEGER = {"type": "string"}, {"type": "integer"}
SESSION = {MCP_ARG_SESSION_ID: STRING}
NOTE = {b.NOTE: {"type": "string", "description": "What the caller should know of this answer; absent when nothing."}}
STATUS = {
    **SESSION,
    b.STATE: {"type": "string", "enum": [b.OPEN, b.CLOSING]},
    b.CONTROL: {
        "type": "string",
        "enum": [one.value for one in Holder],
        "description": "Who controls the page. The agent's actions are refused while it is not the agent.",
    },
    b.SECONDS_LEFT: {"type": "integer", "description": "The most it may still live; an idle one is closed sooner."},
    b.COST_USD: {"type": "string", "description": "What it would be charged if it ended now, in US dollars."},
}
TAKEOVER = {
    b.TAKEOVER: {
        "type": "string",
        "enum": [one.value for one in Takeover],
        "description": "What became of the agent's last request for a person; absent when none is open.",
    }
}
TO = {
    "type": "string",
    "enum": [Holder.PERSON.value, Holder.AGENT.value],
    "description": "Who gets control of the page.",
}
SESSION_PARAMETER = {
    "name": MCP_ARG_SESSION_ID,
    "in": "path",
    "required": True,
    "description": "The session_id the open returned.",
    "schema": STRING,
}
_FOR_BACKENDS = "Only for a key that browser.takeover_keys lists, on sessions of other keys of its team."
_SESSIONS = {
    "type": "array",
    "items": {"type": "object", "required": sorted(STATUS), "properties": {**STATUS, **TAKEOVER, **NOTE}},
}
_LINK = {
    **SESSION,
    b.CODE: {"type": "string", "description": "Opens the live view, once. Whoever has it gets control of the page."},
    b.SECONDS_LEFT: {"type": "integer", "description": "How long the code can still be used."},
}


def control_paths(acting: dict[str, Any], refusals: dict[str, Any]) -> dict[str, Any]:
    changed = {**TAKEOVER, **NOTE}
    asking = {
        "post": {
            "operationId": "browser_request_takeover",
            "summary": "Ask for a person to take the session over from its agent",
            "parameters": [SESSION_PARAMETER],
            "responses": {"200": ok("The session waits for a person.", STATUS, changed), **acting},
        }
    }
    passing = {
        "post": {
            "operationId": "browser_control",
            "summary": "Give a session to a person, or back to its agent",
            "description": _FOR_BACKENDS,
            "parameters": [SESSION_PARAMETER],
            "requestBody": json_body({ARG_TO: TO}, [ARG_TO]),
            "responses": {"200": ok("Control has passed.", STATUS, changed), **refusals},
        }
    }
    listing = {
        "get": {
            "operationId": "browser_sessions",
            "summary": "The sessions this key may take over, and which of them wait for a person",
            "description": _FOR_BACKENDS,
            "responses": {
                "200": ok(
                    "The sessions on your own browser workers that other keys of the team opened.",
                    {b.SESSIONS: _SESSIONS},
                ),
                **refusals,
            },
        }
    }
    linking = {
        "post": {
            "operationId": "browser_live_view",
            "summary": "Make a link to a session's live view, which gives the person who opens it control",
            "description": _FOR_BACKENDS,
            "parameters": [SESSION_PARAMETER],
            "responses": {"200": ok("The new link; one made before stops working.", _LINK), **refusals},
        }
    }
    return {
        b.SESSIONS_PATH: listing,
        b.REQUEST_TAKEOVER_PATH: asking,
        b.CONTROL_PATH: passing,
        b.LIVE_VIEW_PATH: linking,
    }


def json_body(fields: dict[str, Any], required: list[str]) -> dict[str, Any]:
    schema = {"type": "object", "properties": fields, "required": required, "additionalProperties": False}
    return {"required": bool(required), "content": {"application/json": {"schema": schema}}}


def ok(description: str, fields: dict[str, Any], optional: dict[str, Any] | None = None) -> dict[str, Any]:
    schema = {"type": "object", "required": sorted(fields), "properties": {**fields, **(optional or {})}}
    return {"description": description, "content": {"application/json": {"schema": schema}}}
