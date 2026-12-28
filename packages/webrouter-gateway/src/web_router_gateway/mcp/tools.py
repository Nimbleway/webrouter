"""The Gateway's MCP tools: REST's methods, the browser tools and ``fetch_raw``, each only for a key granted it.

A method's call is checked against its REST body model and runs through :func:`~web_router_gateway.api.calls.run_call`,
REST's own path: the same grant, limits, URL policy, holds, settlement and events, so MCP is never a second way to
bill or reach a vendor. Its result is the library's shaped MCP result; a refusal is a tool error whose text is the
REST error body.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import functools
import logging
import sys
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from mcp.types import CallToolResult, Tool

from web_router.constants import MCP_ARG_SESSION_ID, MCP_BROWSER_TOOLS, MCP_TOOL_BROWSER_CLOSE
from web_router.constants_mcp_raw import MCP_MSG_RAW_HINT
from web_router.mcp.masking import render_masked
from web_router.mcp.raw_tool import MIN_PAGE_CHARS, page_end
from web_router.mcp.shaping import max_response_chars, result_budget, shape_extract, shape_search
from web_router.mcp.shaping_answer import shape_answer
from web_router_gateway.api import constants as c
from web_router_gateway.api.bodies import parse
from web_router_gateway.api.calls import has_failures, run_call
from web_router_gateway.api.registry import ApiCode, ApiError
from web_router_gateway.api.routes import METHODS, usd
from web_router_gateway.auth import Principal
from web_router_gateway.browser import Browsers
from web_router_gateway.config.schema_policy import PolicyRule
from web_router_gateway.constants_providers import BROWSER_METHOD, PROFILE_AUTO
from web_router_gateway.execution import Call, Executed, Executor, Grants
from web_router_gateway.execution.constants import HINTS
from web_router_gateway.execution.errors import ExecutionCode, ExecutionError
from web_router_gateway.execution.pipeline import in_thread
from web_router_gateway.limits import Limiter
from web_router_gateway.mcp import constants as m
from web_router_gateway.mcp.browser import browser_tools, run_browser_tool
from web_router_gateway.mcp.handles import KeyHandles
from web_router_gateway.mcp.options import offered, tool_of
from web_router_gateway.mcp.results import refusal, repoint, result

log = logging.getLogger(__name__)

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
    browsers: Browsers | None = None
    handles: KeyHandles = field(default_factory=KeyHandles)

    async def listed(self, principal: Principal) -> list[Tool]:
        """The tools ``principal`` may call: what its grant allows, and ``fetch_raw`` when it allows any.

        Each method offers the options its vendors take now, or every option when no router is free to ask.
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
        if self._browsers(principal):
            tools += browser_tools()
        if tools:
            tools.append(
                Tool(name=m.TOOL_FETCH_RAW, description=m.FETCH_RAW_DESCRIPTION, input_schema=m.FETCH_RAW_SCHEMA)
            )
        return tools

    def methods(self, principal: Principal) -> list[str]:
        allowed = self.grants(principal).methods
        return [method for method in METHODS if method in SHAPERS and (allowed is None or method in allowed)]

    def _browsers(self, principal: Principal) -> Browsers | None:
        """The browser sessions, for a key granted them on a Gateway that offers them."""
        return self.browsers if self.grants(principal).allows_method(BROWSER_METHOD) else None

    async def call(
        self, principal: Principal, name: str, arguments: Mapping[str, Any], retry_key: object
    ) -> CallToolResult:
        """Run tool ``name`` for ``principal``; every refusal comes back as a tool error, never as a transport one."""
        request_id = uuid.uuid4().hex
        try:
            browsers = self._browsers(principal)
            if name == m.TOOL_FETCH_RAW and (browsers or self.methods(principal)):
                # Free, but read no faster than the key's limits allow; no vendor is called, so its lane is left alone.
                async with self.limiter.admit(principal, lane=False):
                    return await asyncio.to_thread(result, name, await self._raw(principal, arguments), request_id)
            if name in MCP_BROWSER_TOOLS and browsers:
                keep, grant = functools.partial(self.handles.add, principal.kid), self.grants(principal)
                closing = name == MCP_TOOL_BROWSER_CLOSE
                if retry_key is not None and not closing:
                    raise ApiError(ApiCode.INVALID_REQUEST, m.MSG_BROWSER_RETRY_KEY)
                # The key's own close is never held back: its session costs money until it ends.
                own = closing and browsers.holds(principal, arguments.get(MCP_ARG_SESSION_ID))
                # Outside the lanes: ``browser.max_sessions`` caps the sessions instead.
                async with contextlib.nullcontext() if own else self.limiter.admit(principal, lane=False):
                    return await run_browser_tool(browsers, principal, grant, name, arguments, request_id, keep)
            if name not in self.methods(principal):  # a tool this key is not shown is refused the same way
                raise ExecutionError(ExecutionCode.METHOD_NOT_ALLOWED)
            if retry_key is not None and not isinstance(retry_key, str):
                raise ApiError(ApiCode.INVALID_REQUEST, m.MSG_BAD_IDEMPOTENCY_KEY)
            sent = {key: value for key, value in arguments.items() if key != c.PROVIDER_FIELD}
            called = dataclasses.replace(parse(name, sent).call, hints=HINTS)
            executed = await run_call(
                self.executor, self.grants, self.rule, self.limiter, principal, called, request_id, retry_key
            )
            notes = _notes(arguments, called, executed)
            return self._shaped(principal, name, executed, request_id, notes)
        except Exception as error:  # a refusal the model can read and act on
            return refusal(error, request_id)

    def _shaped(
        self, principal: Principal, method: str, executed: Executed, request_id: str, notes: list[str]
    ) -> CallToolResult:
        response = executed.response
        raw = None if has_failures(response) else response.raw  # as on REST, never handed back after a failed URL
        record = self.handles.add(principal.kid, method, raw)
        tail = MCP_MSG_RAW_HINT
        if record.raw is None:  # nothing for fetch_raw to return
            why = "failed" if has_failures(response) else "none" if response.raw is None else "size"
            tail = m.MSG_UNKEPT[why]
        added = len(" ".join(notes)) + len(tail) - len(MCP_MSG_RAW_HINT)  # what goes in after the cut
        payload = SHAPERS[method](response, record.handle, budget=max(result_budget(method) - added, 1))
        repoint(payload, tail)
        if notes:
            payload["note"] = " ".join([*notes, *filter(None, [payload.get("note")])])
        vendor = payload.pop(c.PROVIDER_FIELD)
        payload.pop(m.PAYLOAD_VENDOR, None)  # the same name under the library's newer key
        answer = result(method, payload, request_id)
        cost = usd(executed.charged_micros)
        answer.meta = {**(answer.meta or {}), m.META_COST_USD: cost, m.META_PROVIDER: vendor}
        return answer

    async def _raw(self, principal: Principal, arguments: Mapping[str, Any]) -> dict[str, Any]:
        """One page of the payload under the call's handle, cut and masked off the event loop."""
        if unknown := sorted(set(arguments) - m.FETCH_RAW_ARGS):
            raise ApiError(ApiCode.INVALID_REQUEST, m.MSG_RAW_ARGS.format(names=", ".join(unknown)))
        offset = _page_argument(arguments, m.ARG_OFFSET, 0, sys.maxsize) or 0
        max_chars = _page_argument(arguments, m.ARG_MAX_CHARS, MIN_PAGE_CHARS, m.MAX_PAGE_CHARS)
        handle = arguments.get(m.ARG_HANDLE)
        if not isinstance(handle, str):
            raise ApiError(ApiCode.INVALID_REQUEST, m.MSG_NO_HANDLE)
        record = self.handles.get(principal.kid, handle)
        if record is None:
            raise ApiError(ApiCode.INVALID_REQUEST, m.MSG_UNKNOWN_HANDLE.format(handle=handle))
        if record.raw is None:
            raise ApiError(ApiCode.INVALID_REQUEST, m.MSG_NO_RAW.format(handle=handle))
        size = max_chars or min(max_response_chars(), m.MAX_PAGE_CHARS)
        return await asyncio.to_thread(_page, record.raw, handle, offset, size)


def _page_argument(arguments: Mapping[str, Any], name: str, minimum: int, maximum: int) -> int | None:
    value = arguments.get(name)
    if value is not None and (isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum):
        raise ApiError(
            ApiCode.INVALID_REQUEST, m.MSG_RAW_PAGE.format(name=name, minimum=minimum, maximum=maximum, value=value)
        )
    return value


def _page(raw: Any, handle: str, offset: int, max_chars: int) -> dict[str, Any]:
    """One page of ``raw``'s JSON from ``offset``, masked once more first; built per read, so the store bounds it."""
    text = render_masked(raw)
    if offset and offset >= len(text):
        raise ApiError(ApiCode.INVALID_REQUEST, m.MSG_RAW_PAST_END.format(offset=offset, total=len(text)))
    end = page_end(text, offset, max_chars)
    page = {"handle": handle, "page": text[offset:end], "offset": offset, "total_chars": len(text)}
    return {**page, "next_offset": end} if end < len(text) else page


def _notes(arguments: Mapping[str, Any], called: Call, executed: Executed) -> list[str]:
    """What the call did otherwise than ``arguments`` asked, for the agent to read."""
    notes = [m.MSG_PROVIDER_IGNORED] if arguments.get(c.PROVIDER_FIELD) not in (None, PROFILE_AUTO) else []
    if executed.dropped:
        notes.append(m.MSG_HINTS_DROPPED.format(names=" and ".join(executed.dropped)))
    index = called.params.get("index")
    if index is not None and executed.response.index is None:
        notes.append(m.MSG_GENERAL_WEB.format(index=index))
    return notes
