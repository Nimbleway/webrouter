"""The browser session routes: open, read, pass control of and close a session, and one ``POST`` per action.

Each but the three for a backend that takes sessions over runs the MCP tool of the same name
(:func:`~web_router_gateway.mcp.browser.run_browser_tool`), so a session opened through one transport works in the
other, under the same grant, limits, masking and charge. The answer is the
tool's as one JSON object: a snapshot's ``tree`` and a screenshot's base64 ``png`` are fields of it, and a read carries
the ``document`` without the cut MCP makes to fit a model.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

from mcp.types import CallToolResult, ImageContent, TextContent
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from web_router.constants import MCP_ARG_SESSION_ID, MCP_TOOL_BROWSER_CLOSE, MCP_TOOL_BROWSER_OPEN
from web_router.constants_mcp_env import MCP_MSG_BROWSER_READ_ALL, MCP_MSG_BROWSER_READ_MORE
from web_router.constants_mcp_instructions import MCP_UNTRUSTED_MARK
from web_router.mcp.handles import Record
from web_router_gateway.api import constants as c
from web_router_gateway.api import constants_browser as b
from web_router_gateway.api.registry import ApiCode, ApiError
from web_router_gateway.api.routes import (
    NO_STORE_HEADERS,
    REQUEST_ID,
    Handler,
    _principal,
    body_of,
    error_response,
    retry_key_of,
    stopped,
)
from web_router_gateway.body import readable
from web_router_gateway.browser import Browsers
from web_router_gateway.execution import Grants
from web_router_gateway.limits import Limiter
from web_router_gateway.mcp.browser import run_browser_tool
from web_router_gateway.mcp.constants_browser import (
    BROWSER_CONTROL,
    BROWSER_LIVE_VIEW,
    BROWSER_SESSIONS,
    TOOL_BROWSER_STATUS,
    TOOL_REQUEST_TAKEOVER,
)
from web_router_gateway.mcp.results import FETCH_RAW_TAIL


def browser_routes(browsers: Browsers | None, grants: Grants, limiter: Limiter) -> list[Route]:
    """The routes over ``browsers``; without it, each refuses as it does a key not granted browser sessions."""

    def route(path: str, tool: str, method: str) -> Route:
        return Route(path, _handler(browsers, grants, limiter, tool), methods=[method])

    return [
        route(b.SESSIONS_PATH, MCP_TOOL_BROWSER_OPEN, "POST"),
        route(b.SESSION_PATH, TOOL_BROWSER_STATUS, "GET"),
        route(b.SESSION_PATH, MCP_TOOL_BROWSER_CLOSE, "DELETE"),
        route(b.REQUEST_TAKEOVER_PATH, TOOL_REQUEST_TAKEOVER, "POST"),
        route(b.CONTROL_PATH, BROWSER_CONTROL, "POST"),
        route(b.SESSIONS_PATH, BROWSER_SESSIONS, "GET"),
        route(b.LIVE_VIEW_PATH, BROWSER_LIVE_VIEW, "POST"),
        *(route(b.ACTION_PATH.replace("{action}", action), tool, "POST") for action, tool in b.ACTIONS.items()),
    ]


def _handler(browsers: Browsers | None, grants: Grants, limiter: Limiter, tool: str) -> Handler:
    async def handle(request: Request) -> Response:
        request_id, read = uuid.uuid4().hex, []

        def keep(name: str, raw: Any) -> Record:
            read.append(raw)
            return Record(handle="", tool=name)  # REST has no fetch_raw: the page is in the answer

        try:
            principal, arguments = _principal(request), await _arguments(request)
            retry_key = retry_key_of(request) if tool == MCP_TOOL_BROWSER_OPEN else None
            answer = await run_browser_tool(
                browsers, grants, limiter, principal, tool, arguments, request_id, retry_key, keep
            )
            return await run_in_threadpool(_response, answer, read, request_id)  # megabytes, for a screenshot
        except ApiError as error:
            return error_response(ApiError(error.code, readable(b.reworded(error.message))), request_id)
        except Exception as error:  # every refusal is rendered by the registry, never as a stack trace
            return error_response(error, request_id)
        except asyncio.CancelledError as cancel:  # as on a call: only a stop past its grace is answered
            reading = tool in (TOOL_BROWSER_STATUS, BROWSER_SESSIONS)
            return stopped(cancel, request_id, c.MSG_STOPPING_READ if reading else c.MSG_STOPPING)

    return handle


async def _arguments(request: Request) -> dict[str, Any]:
    """The tool's arguments: the body's, when the route takes one, and the session the path names."""
    body = await body_of(request, optional=True) if request.method == "POST" else {}
    if MCP_ARG_SESSION_ID in body and request.path_params:
        raise ApiError(ApiCode.INVALID_REQUEST, b.MSG_SESSION_IN_PATH)
    return {**body, **request.path_params}


def _response(answer: CallToolResult, read: list[Any], request_id: str) -> Response:
    body = dict(answer.structured_content or {})
    if read:
        kept = {name: body[name] for name in (MCP_ARG_SESSION_ID, b.NOTE) if name in body}
        body = {**MCP_UNTRUSTED_MARK, **kept, b.DOCUMENT: read[0]}
    for block in answer.content[1:]:
        if isinstance(block, TextContent):
            body[b.TREE] = block.text
        elif isinstance(block, ImageContent):
            body[b.PNG] = block.data
    if note := b.reworded(_uncut(body.pop(b.NOTE, ""))):
        body[b.NOTE] = note
    text = readable(json.dumps(body, ensure_ascii=False, separators=(",", ":")))
    return Response(text, media_type="application/json", headers={**NO_STORE_HEADERS, REQUEST_ID: request_id})


def _uncut(note: str) -> str:
    """``note`` without what it says of the cut made for MCP, which is always its start."""
    for tail in (FETCH_RAW_TAIL, FETCH_RAW_TAIL.replace(MCP_MSG_BROWSER_READ_ALL, MCP_MSG_BROWSER_READ_MORE)):
        note = note.rpartition(tail)[2].strip()
    return note.replace(b.ALSO_FROM_FETCH_RAW, "")
