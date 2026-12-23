"""The Gateway's MCP tools: REST's methods, each listed only to a key whose grant allows it, plus ``fetch_raw``.

A call is checked against its method's REST body model and runs through :func:`~web_router_gateway.api.calls.run_call`,
REST's own path: the same grant, limits, URL policy, holds, settlement and events, so MCP is never a second way to
bill or reach a vendor. Its result is the library's shaped MCP result; a refusal is a tool error whose text is the
REST error body.
"""

from __future__ import annotations

import dataclasses
import json
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from mcp.types import CallToolResult, ContentBlock, TextContent, Tool

from web_router.mcp.masking import mask_configured, render_masked
from web_router.mcp.shaping import result_budget, shape_extract, shape_search
from web_router.mcp.shaping_answer import shape_answer
from web_router.mcp.untrusted import tool_output
from web_router_gateway.api import constants as c
from web_router_gateway.api.bodies import body_model, parse
from web_router_gateway.api.calls import has_failures, run_call
from web_router_gateway.api.registry import ApiCode, ApiError, failure_of
from web_router_gateway.api.routes import METHODS, usd
from web_router_gateway.auth import Principal
from web_router_gateway.config.schema_policy import PolicyRule
from web_router_gateway.execution import Executed, Executor, Grants
from web_router_gateway.execution.errors import ExecutionCode, ExecutionError
from web_router_gateway.limits import Limiter
from web_router_gateway.mcp import constants as m
from web_router_gateway.mcp.handles import KeyHandles

Shaper = Callable[..., dict[str, Any]]
SHAPERS: dict[str, Shaper] = {"search": shape_search, "extract": shape_extract, "answer": shape_answer}
"""How each method's response is cut to fit a model's context; a method served over MCP needs one."""


@dataclass
class GatewayTools:
    """REST's call path, served as MCP tools."""

    executor: Executor
    grants: Grants
    rule: PolicyRule
    limiter: Limiter
    handles: KeyHandles = field(default_factory=KeyHandles)

    def listed(self, principal: Principal) -> list[Tool]:
        """The tools ``principal`` may call: each method its grant allows, and ``fetch_raw`` when it allows any."""
        methods = self.methods(principal)
        tools = [_method_tool(method) for method in methods]
        if methods:
            tools.append(
                Tool(name=m.TOOL_FETCH_RAW, description=m.FETCH_RAW_DESCRIPTION, input_schema=m.FETCH_RAW_SCHEMA)
            )
        return tools

    def methods(self, principal: Principal) -> list[str]:
        allowed = self.grants(principal).methods
        return [method for method in METHODS if method in SHAPERS and (allowed is None or method in allowed)]

    async def call(
        self, principal: Principal, name: str, arguments: Mapping[str, Any], retry_key: object
    ) -> CallToolResult:
        """Run tool ``name`` for ``principal``; every refusal comes back as a tool error, never as a transport one."""
        request_id = uuid.uuid4().hex
        try:
            if name == m.TOOL_FETCH_RAW and self.methods(principal):
                return _result(name, self._raw(principal, arguments), request_id)
            if name not in self.methods(principal):  # a tool this key is not shown is refused the same way
                raise ExecutionError(ExecutionCode.METHOD_NOT_ALLOWED)
            if retry_key is not None and not isinstance(retry_key, str):
                raise ApiError(ApiCode.INVALID_REQUEST, m.MSG_BAD_IDEMPOTENCY_KEY)
            parsed = parse(name, dict(arguments))
            executed = await run_call(
                self.executor, self.grants, self.rule, self.limiter, principal, parsed.call, request_id, retry_key
            )
            return self._shaped(principal, name, executed, request_id)
        except Exception as error:  # a refusal the model can read and act on
            return refusal(error, request_id)

    def _shaped(self, principal: Principal, method: str, executed: Executed, request_id: str) -> CallToolResult:
        response = executed.response
        raw = None if has_failures(response) else response.raw  # as on REST, never handed back after a failed URL
        record = self.handles.add(principal.kid, method, raw)
        payload = SHAPERS[method](response, record.handle, budget=result_budget(method))
        result = _result(method, payload, request_id)
        result.meta = {**(result.meta or {}), m.META_COST_USD: usd(executed.charged_micros)}
        return result

    def _raw(self, principal: Principal, arguments: Mapping[str, Any]) -> dict[str, Any]:
        handle = arguments.get(m.ARG_HANDLE)
        if not isinstance(handle, str):
            raise ApiError(ApiCode.INVALID_REQUEST, m.MSG_NO_HANDLE)
        record = self.handles.get(principal.kid, handle)
        if record is None:
            raise ApiError(ApiCode.INVALID_REQUEST, m.MSG_UNKNOWN_HANDLE.format(handle=handle))
        if record.raw is None:
            raise ApiError(ApiCode.INVALID_REQUEST, m.MSG_NO_RAW.format(handle=handle))
        return {"handle": record.handle, "tool": record.tool, "raw": mask_configured(record.raw)}


def refusal(error: BaseException, request_id: str) -> CallToolResult:
    """``error`` as a tool error: REST's error body, with ``retry_after`` in its details where REST sends the header."""
    failure = failure_of(error)
    retry_after = failure.headers().get(c.HEADER_RETRY_AFTER)
    if retry_after is not None:
        failure = dataclasses.replace(failure, details={**failure.details, m.FIELD_RETRY_AFTER: int(retry_after)})
    body = failure.body(request_id)
    return CallToolResult(content=[TextContent(text=json.dumps(body))], is_error=True, _meta=_meta(request_id))


def _method_tool(method: str) -> Tool:
    schema = body_model(method).model_json_schema()
    schema["properties"].pop(c.INCLUDE_RAW_FIELD, None)
    return Tool(name=method, description=m.DESCRIPTIONS[method], input_schema=schema)


def _result(name: str, payload: dict[str, Any], request_id: str) -> CallToolResult:
    text = render_masked(tool_output(name, payload).payload)
    content: list[ContentBlock] = [TextContent(text=text)]
    return CallToolResult(content=content, structured_content=json.loads(text), _meta=_meta(request_id))


def _meta(request_id: str) -> dict[str, Any]:
    return {m.META_REQUEST_ID: request_id}
