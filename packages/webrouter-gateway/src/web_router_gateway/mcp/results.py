"""How a tool's answer and its refusal become MCP results."""

from __future__ import annotations

import base64
import dataclasses
import json
from typing import Any

from mcp.types import CallToolResult, ContentBlock, ImageContent, TextContent

from web_router.constants import MCP_MIME_PNG
from web_router.constants_mcp_raw import MCP_MSG_RAW_HINT
from web_router.mcp.masking import mask_configured, render_masked
from web_router.mcp.shaping import ToolOutput
from web_router.mcp.untrusted import tool_output
from web_router_gateway.api import constants as c
from web_router_gateway.api.registry import failure_of
from web_router_gateway.mcp import constants as m


def repoint(payload: dict[str, Any], tail: str) -> None:
    """Have the cut note of ``payload``, if it has one, say ``tail`` in place of the usual ``fetch_raw`` hint."""
    if isinstance(payload.get("note"), str):
        payload["note"] = payload["note"].replace(MCP_MSG_RAW_HINT, tail)


def result(name: str, payload: dict[str, Any] | ToolOutput, request_id: str) -> CallToolResult:
    """``payload`` as JSON text, followed by a snapshot's tree or a screenshot when it has one."""
    output = tool_output(name, payload)
    text = render_masked(output.payload)
    content: list[ContentBlock] = [TextContent(text=text)]
    if output.text is not None:
        content.append(TextContent(text=mask_configured(output.text)))
    if output.png is not None:
        content.append(ImageContent(data=base64.b64encode(output.png).decode("ascii"), mime_type=MCP_MIME_PNG))
    return CallToolResult(content=content, structured_content=json.loads(text), _meta={m.META_REQUEST_ID: request_id})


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
