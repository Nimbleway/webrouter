"""The ``browser_*`` tools: a key opens a browser session, acts on it, reads where it stands and closes it.

The actions are the library's own, run on the session the call names. Each is free; the session is what is billed. The
REST routes (:mod:`web_router_gateway.api.browser`) run these same tools.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
from collections.abc import Callable, Mapping
from typing import Any

from mcp.types import CallToolResult, Tool

from web_router.constants import (
    MCP_ARG_SESSION_ID,
    MCP_MSG_MISSING_ARGUMENT,
    MCP_TOOL_BROWSER_CLOSE,
    MCP_TOOL_BROWSER_OPEN,
    MCP_TOOL_PROPERTIES,
    MCP_TOOL_REQUIRED,
)
from web_router.constants_mcp import MCP_MSG_UNKNOWN_ARGUMENTS, MCP_NO_ARGUMENTS
from web_router.mcp.browser_actions import BrowserActions
from web_router.mcp.browsers import BrowserToolError
from web_router.mcp.handles import Record
from web_router.mcp.masking import mask_configured, mask_configured_text
from web_router.mcp.untrusted import tool_output
from web_router_gateway.api import constants_browser as f
from web_router_gateway.api.registry import ApiCode, ApiError
from web_router_gateway.auth import Principal
from web_router_gateway.browser import Browsers, Session
from web_router_gateway.config.schema_browser import Browser, Captcha
from web_router_gateway.constants_providers import BROWSER_METHOD
from web_router_gateway.execution import Grant, Grants
from web_router_gateway.execution.errors import ExecutionCode, ExecutionError
from web_router_gateway.limits import Limiter
from web_router_gateway.mcp import constants_browser as b
from web_router_gateway.mcp.browser_control import ask_for_person, pass_control, status
from web_router_gateway.mcp.results import result

_SESSION = MCP_TOOL_PROPERTIES[MCP_TOOL_BROWSER_CLOSE]
PROPERTIES = {
    **MCP_TOOL_PROPERTIES,
    b.TOOL_BROWSER_STATUS: _SESSION,
    b.TOOL_REQUEST_TAKEOVER: _SESSION,
    b.BROWSER_CONTROL: {**_SESSION, b.ARG_TO: {"type": "string"}},
}
REQUIRED = {
    **MCP_TOOL_REQUIRED,
    b.TOOL_BROWSER_STATUS: (MCP_ARG_SESSION_ID,),
    b.TOOL_REQUEST_TAKEOVER: (MCP_ARG_SESSION_ID,),
    b.BROWSER_CONTROL: (MCP_ARG_SESSION_ID, b.ARG_TO),
}
_TYPES: dict[str, type | tuple[type, ...]] = {"string": str, "integer": int, "number": (int, float), "boolean": bool}


def properties(tool: str, captcha: Captcha | None) -> dict[str, Any]:
    """The arguments ``tool`` takes. ``browser_open`` has one at most: the operator chooses the rest."""
    if tool != MCP_TOOL_BROWSER_OPEN:
        listed: dict[str, Any] = PROPERTIES[tool]
        return listed
    if captcha is None:
        return {}
    text = b.SOLVE_DESCRIPTION.format(sites=", ".join(captcha.sites), usd=captcha.session_usd)
    return {b.ARG_SOLVE_CAPTCHAS: {"type": "boolean", "description": text}}


def browser_tools(settings: Browser) -> list[Tool]:
    opening = b.BROWSER_DESCRIPTIONS[MCP_TOOL_BROWSER_OPEN].format(minutes=settings.max_minutes)
    descriptions = {**b.BROWSER_DESCRIPTIONS, MCP_TOOL_BROWSER_OPEN: opening}
    return [
        Tool(
            name=name,
            description=descriptions[name],
            input_schema={
                "type": "object",
                "properties": properties(name, settings.captcha),
                "required": list(REQUIRED[name]),
                "additionalProperties": False,
            },
        )
        for name in b.BROWSER_TOOLS
        if name != b.TOOL_REQUEST_TAKEOVER or settings.takeover_keys
    ]


async def run_browser_tool(
    browsers: Browsers | None,
    grants: Grants,
    limiter: Limiter,
    principal: Principal,
    name: str,
    arguments: Mapping[str, Any],
    request_id: str,
    retry_key: str | None,
    keep: Callable[..., Record],
) -> CallToolResult:
    """Run one of the tools for ``principal``, refused when its grant or this Gateway does not offer them.

    ``keep`` is given the page ``browser_read`` read, whole and masked. ``retry_key`` keeps a repeated
    ``browser_open`` from opening a second session; the other tools do not use it.
    """
    grant = grants(principal)
    if browsers is None or not grant.allows_method(BROWSER_METHOD):
        raise ExecutionError(ExecutionCode.METHOD_NOT_ALLOWED)
    # A close is never held back: the session costs money until it ends.
    async with contextlib.nullcontext() if name == MCP_TOOL_BROWSER_CLOSE else limiter.admit(principal):
        return await _run(browsers, principal, grant, name, arguments, request_id, retry_key, keep)


async def _run(
    browsers: Browsers,
    principal: Principal,
    grant: Grant,
    name: str,
    arguments: Mapping[str, Any],
    request_id: str,
    retry_key: str | None,
    keep: Callable[..., Record],
) -> CallToolResult:
    given = _checked(name, arguments, properties(name, browsers.settings.captcha))
    if name == MCP_TOOL_BROWSER_OPEN:
        solve = given.get(b.ARG_SOLVE_CAPTCHAS, False)
        opened = await browsers.open(principal, grant, request_id, retry_key, solve_captchas=solve)
        note = b.MSG_OPENED.format(minutes=browsers.settings.max_minutes)
        answer = {MCP_ARG_SESSION_ID: opened.id, f.STATE: f.OPEN, f.NOTE: note}
        return result(name, _warned(answer, opened), request_id)  # a retry may find a session about to end
    if name == b.BROWSER_CONTROL:
        return result(name, await pass_control(browsers, principal, given), request_id)
    if name == b.TOOL_BROWSER_STATUS:
        session = browsers.find_to_read(principal, given[MCP_ARG_SESSION_ID])
        return result(name, _warned(status(session), session), request_id)
    session = browsers.find(principal, given[MCP_ARG_SESSION_ID])
    if name == MCP_TOOL_BROWSER_CLOSE:  # through its owner, so the answer waits until it is released and charged
        await session.close()
        unconfirmed = {} if session.released else {f.NOTE: b.MSG_UNCONFIRMED}
        return result(name, {MCP_ARG_SESSION_ID: session.id, f.STATE: f.CLOSED, **unconfirmed}, request_id)

    if name == b.TOOL_REQUEST_TAKEOVER:
        return result(name, _warned(ask_for_person(browsers, session), session), request_id)
    if session.control:
        session.control.check()

    def keep_masked(tool: str, raw: Any) -> Record:
        return keep(tool, mask_configured(raw))

    with session.masking():
        actions = BrowserActions(session.pages, keep_masked, lambda _, checked: dict(checked)).handlers()
        try:
            output = tool_output(name, await actions[name](given))
            if len(output.png or b"") > b.MAX_SCREENSHOT_BYTES:
                raise ValueError(b.MSG_LARGE_SCREENSHOT)
            output = dataclasses.replace(output, payload=_warned(output.payload, session))
            return await asyncio.to_thread(result, name, output, request_id)
        except (BrowserToolError, ValueError) as error:  # the library's words for the agent, already scrubbed
            raise ApiError(ApiCode.INVALID_REQUEST, _reworded(mask_configured_text(str(error)))) from None


def _warned(payload: dict[str, Any], session: Session) -> dict[str, Any]:
    """``payload``, its note ending with the warning of a session that ends early for want of budget."""
    warning = session.term.warning()
    return {**payload, f.NOTE: f"{payload.get(f.NOTE) or ''} {warning}".strip()} if warning else payload


def _checked(tool: str, arguments: Mapping[str, Any], takes: Mapping[str, Any]) -> dict[str, Any]:
    """``arguments`` that were set, once each is one of ``takes``, of its type, and none ``tool`` needs is missing."""
    given = {name: value for name, value in arguments.items() if value is not None}
    if unknown := sorted(set(given) - set(takes)):
        text = MCP_MSG_UNKNOWN_ARGUMENTS.format(
            tool=tool, names=", ".join(unknown), allowed=", ".join(takes) or MCP_NO_ARGUMENTS
        )
        raise ApiError(ApiCode.INVALID_REQUEST, text)
    for name in REQUIRED[tool]:
        if name not in given:
            raise ApiError(ApiCode.INVALID_REQUEST, MCP_MSG_MISSING_ARGUMENT.format(tool=tool, name=name))
    for name, value in given.items():
        kind = takes[name]["type"]
        if not isinstance(value, _TYPES[kind]) or isinstance(value, bool) != (kind == "boolean"):
            raise ApiError(ApiCode.INVALID_REQUEST, b.MSG_BAD_TYPE.format(tool=tool, name=name, kind=kind))
        if isinstance(value, int) and value.bit_length() > b.MAX_NUMBER_BITS:
            raise ApiError(ApiCode.INVALID_REQUEST, b.MSG_BAD_SIZE.format(tool=tool, name=name))
    return given


def _reworded(text: str) -> str:
    for library, ours in b.REWORDED.items():
        text = text.replace(library, ours)
    return text
