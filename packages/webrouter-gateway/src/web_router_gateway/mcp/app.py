"""``/mcp``: the Gateway's tools over stateless streamable HTTP, behind the data listener's client and key checks.

The app sits inside the data app, so a request reaches it only once its client address is resolved and its key
authenticated: a missing or wrong key is refused with 401 before any MCP message is read. Each request is answered
on its own, with no session kept between requests, and the tools are resolved for that request's key.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from contextvars import ContextVar
from typing import Any

from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolRequestParams, CallToolResult, ListToolsResult, PaginatedRequestParams
from starlette.requests import Request
from starlette.responses import JSONResponse

from web_router_gateway._version import __version__
from web_router_gateway.api import constants as c
from web_router_gateway.api.calls import cut_off_at_stop
from web_router_gateway.api.registry import ApiCode, ApiError
from web_router_gateway.api.routes import error_response
from web_router_gateway.auth import AuthCode, AuthError, Principal
from web_router_gateway.auth.middleware import Message, Receive, Scope, Send
from web_router_gateway.body import BodyRefused, read_body
from web_router_gateway.errors import NO_STORE, NO_STORE_HEADERS
from web_router_gateway.execution.pipeline import outliving_cancels
from web_router_gateway.mcp import constants as m
from web_router_gateway.mcp.tools import GatewayTools

# Callers prove who they are with a bearer key a browser never attaches on its own, so the Host check guards nothing.
_NO_HOST_CHECK = TransportSecuritySettings(enable_dns_rebinding_protection=False)

_CALLS: ContextVar[list[asyncio.Future[CallToolResult]]] = ContextVar("calls")
"""The tool calls the current request started."""


class McpApp:
    """The ASGI app the data listener mounts at :data:`~constants.MCP_PATH`."""

    def __init__(self, tools: GatewayTools) -> None:
        self.server = gateway_server(tools)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("method") != "POST":  # stateless: no GET stream to wait on, no session to DELETE
            await _refuse(ApiError(ApiCode.HTTP_METHOD_NOT_SUPPORTED, m.MSG_POST_ONLY), scope, receive, send)
            return
        try:  # read here, within REST's bound, so the SDK never reads a body of any size whole
            body = await read_body(Request(scope, receive), c.MAX_BODY_BYTES)
        except BodyRefused:
            await _refuse(ApiError(ApiCode.INVALID_REQUEST, c.MSG_BODY_TOO_LARGE), scope, receive, send)
            return
        manager = StreamableHTTPSessionManager(
            self.server, stateless=True, json_response=True, security_settings=_NO_HOST_CHECK
        )
        calls: list[asyncio.Future[CallToolResult]] = []
        _CALLS.set(calls)
        started: list[Message] = []

        async def sending(message: Message) -> None:
            if message["type"] == "http.response.start":  # as on REST, an answer to a keyed call is never cached
                message["headers"] = [*message.get("headers", ()), NO_STORE]
            await send(message)
            if message["type"] == "http.response.start":  # only a start that went out rules out another answer
                started.append(message)

        try:
            async with manager.run():
                await manager.handle_request(scope, _replaying(body, receive), sending)
        except asyncio.CancelledError as cancel:  # as on REST: a caller that hangs up cancels nothing; a stop does
            for call in calls:  # each call sees the one cancel a REST call sees, and is waited for
                call.cancel(*cancel.args)
            await outliving_cancels(asyncio.gather(*calls, return_exceptions=True))
            if started or not cut_off_at_stop(cancel):  # an answer already under way cannot be replaced
                raise
            finished = _finished(body, calls)
            if finished is not None:  # the stop landed while the SDK handed on a finished call: answer it
                await JSONResponse(finished, headers=NO_STORE_HEADERS)(scope, receive, send)
                return
            await _refuse(ApiError(ApiCode.GATEWAY_STOPPING, c.MSG_STOPPING), scope, receive, send)


def _finished(body: bytes, calls: list[asyncio.Future[CallToolResult]]) -> dict[str, Any] | None:
    """The JSON-RPC answer of the request's call, if it finished before the stop cut the request off."""
    done = [call for call in calls if call.done() and not call.cancelled() and call.exception() is None]
    if not done:
        return None
    request = json.loads(body)  # a call ran, so the SDK read this body as one JSON-RPC request
    result = done[0].result().model_dump(mode="json", by_alias=True, exclude_none=True)
    return {"jsonrpc": "2.0", "id": request.get("id"), "result": result}


async def _refuse(error: ApiError, scope: Scope, receive: Receive, send: Send) -> None:
    """``error`` as REST answers it: no JSON-RPC message was answered, so the refusal is the HTTP response."""
    await error_response(error, uuid.uuid4().hex)(scope, receive, send)


def gateway_server(tools: GatewayTools) -> Server[object]:
    async def on_list_tools(
        context: ServerRequestContext[object], params: PaginatedRequestParams | None
    ) -> ListToolsResult:
        return ListToolsResult(tools=await tools.listed(principal_of(context)))

    async def on_call_tool(context: ServerRequestContext[object], params: CallToolRequestParams) -> CallToolResult:
        retry_key = (params.meta or {}).get(m.META_IDEMPOTENCY_KEY)
        call = asyncio.ensure_future(tools.call(principal_of(context), params.name, params.arguments or {}, retry_key))
        _CALLS.get().append(call)
        # The SDK cancels its task again and again, which would cut short the executor's give-back of a hold: the
        # call runs apart, and the request cancels it once, as REST's server does.
        return await asyncio.shield(call)

    return Server(
        m.SERVER_NAME,
        version=__version__,
        instructions=m.INSTRUCTIONS,
        on_list_tools=on_list_tools,
        on_call_tool=on_call_tool,
    )


def _replaying(body: bytes, receive: Receive) -> Receive:
    """``receive`` with the body already read handed back first, then the client's own messages, such as a hang-up."""
    pending = [{"type": "http.request", "body": body, "more_body": False}]

    async def replay() -> Any:
        return pending.pop() if pending else await receive()

    return replay


def principal_of(context: ServerRequestContext[object]) -> Principal:
    """The key the data app authenticated for this request; with none, the request is refused, never served."""
    principal = getattr(context.request, "scope", {}).get("state", {}).get("principal")
    if not isinstance(principal, Principal):
        raise AuthError(AuthCode.INVALID_KEY)
    return principal
