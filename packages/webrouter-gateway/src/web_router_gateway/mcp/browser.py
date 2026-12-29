"""The ``browser_*`` tools: a key opens one cloud browser session, acts on it and closes it.

The actions are the library's own, run on the one session the key holds. Each is free; the session is what is billed.
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Callable, Mapping
from typing import Any

from mcp.types import CallToolResult, Tool

from web_router.constants import (
    MCP_ARG_SESSION_ID,
    MCP_BROWSER_TOOLS,
    MCP_MSG_MISSING_ARGUMENT,
    MCP_TOOL_BROWSER_CLOSE,
    MCP_TOOL_BROWSER_OPEN,
    MCP_TOOL_PROPERTIES,
    MCP_TOOL_REQUIRED,
)
from web_router.constants_mcp import MCP_MSG_UNKNOWN_ARGUMENTS, MCP_NO_ARGUMENTS
from web_router.constants_mcp_browser import MCP_MSG_BROWSER_READ_CUT
from web_router.constants_mcp_instructions import MCP_UNTRUSTED_MARK
from web_router.constants_mcp_raw import MCP_MSG_RAW_HINT_MORE
from web_router.mcp.browser_actions import BrowserActions
from web_router.mcp.browsers import BrowserToolError
from web_router.mcp.handles import Record
from web_router.mcp.masking import mask_configured, mask_configured_text
from web_router.mcp.shaping import ToolOutput
from web_router_gateway.api import constants as c
from web_router_gateway.api.registry import ApiCode, ApiError
from web_router_gateway.auth import Principal
from web_router_gateway.browser import Browsers
from web_router_gateway.browser.meter import captcha_fee
from web_router_gateway.config.schema_browser import Captcha
from web_router_gateway.execution import Grant
from web_router_gateway.mcp import constants as m
from web_router_gateway.mcp import constants_browser as b
from web_router_gateway.mcp.results import repoint, result

_TYPES: dict[str, type | tuple[type, ...]] = {"string": str, "integer": int, "number": (int, float), "boolean": bool}


def properties(tool: str, captcha: Captcha | None) -> dict[str, Any]:
    """The arguments ``tool`` takes. ``browser_open`` has one at most: the operator chooses the rest."""
    if tool != MCP_TOOL_BROWSER_OPEN:
        return dict(MCP_TOOL_PROPERTIES[tool])
    if captcha is None:
        return {}
    usd = f"{captcha_fee(captcha).normalize():f}"  # every digit of the price, and never an exponent
    text = b.SOLVE_DESCRIPTION.format(sites=", ".join(captcha.sites), usd=usd)
    return {b.ARG_SOLVE_CAPTCHAS: {"type": "boolean", "description": text}}


def browser_tools(captcha: Captcha | None) -> list[Tool]:
    return [
        Tool(
            name=name,
            description=b.BROWSER_DESCRIPTIONS[name],
            input_schema={
                "type": "object",
                "properties": properties(name, captcha),
                "required": list(MCP_TOOL_REQUIRED[name]),
                "additionalProperties": False,
            },
        )
        for name in MCP_BROWSER_TOOLS
    ]


async def run_browser_tool(
    browsers: Browsers,
    principal: Principal,
    grant: Grant,
    name: str,
    arguments: Mapping[str, Any],
    request_id: str,
    keep: Callable[..., Record],
) -> CallToolResult:
    """Run one of the tools for ``principal``; ``keep`` stores the page ``browser_read`` read for ``fetch_raw``."""
    given = _checked(name, arguments, properties(name, browsers.captcha))
    if name == MCP_TOOL_BROWSER_OPEN:
        opened = await browsers.open(
            principal, grant, request_id, solve_captchas=given.get(b.ARG_SOLVE_CAPTCHAS, False)
        )
        return result(name, {MCP_ARG_SESSION_ID: opened.id, "state": "open", "note": b.MSG_OPENED}, request_id)
    session = browsers.find(principal, given[MCP_ARG_SESSION_ID])
    if name == MCP_TOOL_BROWSER_CLOSE:  # through its owner, so the answer waits until it is released and charged
        await session.close()
        # Unconfirmed, the charge is the full price, whether it is recorded now or later: that note covers both.
        note = b.MSG_UNCONFIRMED if not session.released else None if session.settled else b.MSG_UNRECORDED
        closed = {MCP_ARG_SESSION_ID: session.id, "state": "closed"}
        return result(name, {**closed, "note": note} if note else closed, request_id)

    def keep_masked(tool: str, raw: Any, text: str | None = None) -> Record:  # ``text`` is not kept: ``raw`` holds it
        return keep(tool, mask_configured(raw))

    with session.masking():
        actions = BrowserActions(session.pages, keep_masked, lambda _, checked: dict(checked), text_pages=False)
        try:
            output = await actions.handlers()[name](given)
            if isinstance(output, ToolOutput) and len(output.png or b"") > b.MAX_SCREENSHOT_BYTES:
                raise ValueError(b.MSG_LARGE_SCREENSHOT)
        except (BrowserToolError, ValueError) as error:  # the library's words for the agent
            text = _reworded(mask_configured_text(str(error))) if session.usable else b.MSG_ENDED
            raise ApiError(ApiCode.INVALID_REQUEST, text, MCP_UNTRUSTED_MARK) from None
        if not session.usable:  # the library takes a session's own values out of an answer only while it is open
            raise ApiError(ApiCode.INVALID_REQUEST, b.MSG_ENDED)
        named = {}
        if isinstance(output, dict) and c.VENDOR_FIELD in output:  # a read: the agent is not told the vendor
            named = {m.META_VENDOR: output.pop(c.VENDOR_FIELD)}
            output.pop(c.OLD_VENDOR_FIELD, None)
            if MCP_MSG_BROWSER_READ_CUT in output.get("note", ""):  # its end is not in ``fetch_raw`` either
                repoint(output, MCP_MSG_RAW_HINT_MORE)
        answer = await asyncio.to_thread(result, name, output, request_id)
        answer.meta = {**(answer.meta or {}), **named}
        return answer


def _checked(tool: str, arguments: Mapping[str, Any], takes: Mapping[str, Any]) -> dict[str, Any]:
    """``arguments`` that were set, once each is one of ``takes``, of its type, and none ``tool`` needs is missing.

    The library checks the same inside its own server, against arguments the Gateway does not offer.
    """
    given = {name: value for name, value in arguments.items() if value is not None}
    if unknown := sorted(set(given) - set(takes)):
        text = MCP_MSG_UNKNOWN_ARGUMENTS.format(
            tool=tool, names=", ".join(unknown), allowed=", ".join(takes) or MCP_NO_ARGUMENTS
        )
        raise ApiError(ApiCode.INVALID_REQUEST, text)
    for name in MCP_TOOL_REQUIRED[tool]:
        if name not in given:
            raise ApiError(ApiCode.INVALID_REQUEST, MCP_MSG_MISSING_ARGUMENT.format(tool=tool, name=name))
    for name, value in given.items():
        kind = takes[name]["type"]
        wrong = not isinstance(value, _TYPES[kind]) or isinstance(value, bool) != (kind == "boolean")
        if wrong or (
            kind != "string" and not abs(value) <= sys.float_info.max
        ):  # JSON may hold NaN, 1e999 or 400 digits
            raise ApiError(ApiCode.INVALID_REQUEST, b.MSG_BAD_TYPE.format(tool=tool, name=name, kind=kind))
    return given


def _reworded(text: str) -> str:
    for library, ours in b.REWORDED.items():
        text = text.replace(library, ours)
    return text
