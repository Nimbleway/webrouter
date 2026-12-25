"""The Gateway's MCP tools: REST's methods, each listed only to a key whose grant allows it, plus ``fetch_raw``
and, beside ``live_data``, its catalogue.

A call is checked against its method's REST body model and runs through :func:`~web_router_gateway.api.calls.run_call`,
REST's own path: the same grant, limits, URL policy, holds, settlement and events, so MCP is never a second way to
bill or reach a vendor. A catalogue read runs through REST's own catalogue read in the same way, and is free. Its
result is the library's shaped MCP result; a refusal is a tool error whose text is the REST error body.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from mcp.types import CallToolResult, ContentBlock, TextContent, Tool

from web_router.mcp.masking import render_masked
from web_router.mcp.shaping import result_budget, shape_extract, shape_search
from web_router.mcp.shaping_answer import shape_answer
from web_router.mcp.shaping_live_data import shape_live_data
from web_router.mcp.untrusted import tool_output
from web_router_gateway.api import constants as c
from web_router_gateway.api.bodies import parse
from web_router_gateway.api.calls import reported, run_call, unkept
from web_router_gateway.api.registry import ApiCode, ApiError, failure_of
from web_router_gateway.api.routes import METHODS, usd
from web_router_gateway.auth import Principal
from web_router_gateway.config.schema_policy import PolicyRule
from web_router_gateway.constants_providers import PROFILE_AUTO
from web_router_gateway.execution import Call, Executed, Executor, Grants
from web_router_gateway.execution.constants import HINTS, LIVE_DATA
from web_router_gateway.execution.errors import ExecutionCode, ExecutionError
from web_router_gateway.execution.pipeline import in_thread
from web_router_gateway.limits import Limiter
from web_router_gateway.mcp import constants as m
from web_router_gateway.mcp.catalogue import ARGS, catalogue_tools, read
from web_router_gateway.mcp.handles import KeyHandles
from web_router_gateway.mcp.options import offered, tool_of
from web_router_gateway.mcp.raw import FETCH_RAW_TAIL, read_raw, repoint, tail

log = logging.getLogger(__name__)

Shaper = Callable[..., dict[str, Any]]
SHAPERS: dict[str, Shaper] = {"search": shape_search, "extract": shape_extract, "answer": shape_answer}
SHAPERS[LIVE_DATA] = shape_live_data
"""How each method's response is cut to fit a model's context; a method served over MCP needs one."""


@dataclass
class GatewayTools:
    """REST's call path, served as MCP tools."""

    executor: Executor
    grants: Grants
    rule: PolicyRule
    limiter: Limiter
    handles: KeyHandles = field(default_factory=KeyHandles)
    catalogue: KeyHandles = field(default_factory=lambda: KeyHandles(m.CATALOGUE_RECORDS, m.CATALOGUE_RAW_BYTES))

    async def listed(self, principal: Principal) -> list[Tool]:
        """The tools ``principal`` may call: each method its grant allows, and ``fetch_raw`` when it allows any.

        Each offers the options its vendors take now, or every option when no router is free to ask.
        """
        methods, grant = self.methods(principal), self.grants(principal)
        tools: list[Tool] = []
        try:
            async with self.executor.lease(grant) as router:
                for method in methods:  # off the loop: each prices one sample call per option and value
                    tools.append(await in_thread(offered, router, grant, self.rule.unpriced, method))
        except ExecutionError as error:
            log.warning("no router to ask what the MCP tools can run (%s): every option is listed", error.code)
            tools = [tool_of(method) for method in methods]
        if LIVE_DATA in methods:
            tools.extend(catalogue_tools())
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
                async with self.limiter.admit(principal):  # free, but read no faster than the key's limits allow
                    raw = await read_raw((self.handles, self.catalogue), principal, arguments)
                    return await asyncio.to_thread(_result, name, raw, request_id)
            if name in ARGS and LIVE_DATA in self.methods(principal):  # free, checked and admitted as on REST
                found = await read(self.executor, self.grants, self.limiter, self.catalogue, principal, name, arguments)
                return await asyncio.to_thread(_result, name, found, request_id)
            if name not in self.methods(principal):  # a tool this key is not shown is refused the same way
                raise ExecutionError(ExecutionCode.METHOD_NOT_ALLOWED)
            if retry_key is not None and not isinstance(retry_key, str):
                raise ApiError(ApiCode.INVALID_REQUEST, m.MSG_BAD_IDEMPOTENCY_KEY)
            sent = {k: v for k, v in arguments.items() if k != c.PROVIDER_FIELD or name == LIVE_DATA}  # a source's own
            called = dataclasses.replace(parse(name, sent).call, hints=HINTS)
            executed = await run_call(
                self.executor, self.grants, self.rule, self.limiter, principal, called, request_id, retry_key
            )
            notes = _notes(arguments if name != LIVE_DATA else {}, called, executed)
            return self._shaped(principal, name, executed, request_id, notes)
        except Exception as error:  # a refusal the model can read and act on
            return refusal(error, request_id)

    def _shaped(
        self, principal: Principal, method: str, executed: Executed, request_id: str, notes: list[str]
    ) -> CallToolResult:
        response = executed.response
        why = unkept(method, response)  # as on REST: never handed back after a failed URL or withheld words
        notes = [*notes, m.MSG_BACKEND_REPORTED] if why == "withheld" or reported(method, response) else notes
        record = self.handles.add(principal.kid, method, None if why else response.raw)
        ending = tail(record, why, response.raw)
        added = len(" ".join(notes)) + len(ending) - len(FETCH_RAW_TAIL)  # what goes in after the cut
        payload = SHAPERS[method](response, record.handle, budget=max(result_budget(method) - added, 1))
        repoint(payload, record, ending)
        if notes:
            payload["note"] = " ".join([*notes, *filter(None, [payload.get("note")])])
        vendor = payload.pop(c.PROVIDER_FIELD)
        result = _result(method, payload, request_id)
        result.meta = {**(result.meta or {}), m.META_COST_USD: usd(executed.charged_micros), m.META_PROVIDER: vendor}
        return result


def refusal(error: BaseException, request_id: str) -> CallToolResult:
    """``error`` as a tool error: REST's error body, with ``retry_after`` in its details where REST sends the header."""
    failure = failure_of(error)
    retry_after = failure.headers().get(c.HEADER_RETRY_AFTER)
    if retry_after is not None:
        failure = dataclasses.replace(failure, details={**failure.details, m.FIELD_RETRY_AFTER: int(retry_after)})
    body = failure.body(request_id)
    return CallToolResult(
        content=[TextContent(text=json.dumps(body))], is_error=True, _meta={m.META_REQUEST_ID: request_id}
    )


def _notes(arguments: Mapping[str, Any], called: Call, executed: Executed) -> list[str]:
    """What the call did otherwise than ``arguments`` asked, for the agent to read."""
    notes = [m.MSG_PROVIDER_IGNORED] if arguments.get(c.PROVIDER_FIELD) not in (None, PROFILE_AUTO) else []
    if executed.dropped:
        notes.append(m.MSG_HINTS_DROPPED.format(names=" and ".join(executed.dropped)))
    index = called.params.get("index")
    if index is not None and executed.response.index is None:
        notes.append(m.MSG_GENERAL_WEB.format(index=index))
    return notes


def _result(name: str, payload: dict[str, Any], request_id: str) -> CallToolResult:
    text = render_masked(tool_output(name, payload).payload)
    content: list[ContentBlock] = [TextContent(text=text)]
    return CallToolResult(content=content, structured_content=json.loads(text), _meta={m.META_REQUEST_ID: request_id})
