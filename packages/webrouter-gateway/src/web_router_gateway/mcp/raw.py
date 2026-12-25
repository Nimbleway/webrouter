"""``fetch_raw``: a page of the payload a key's own result kept, and what a cut result says when it kept none."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Mapping
from typing import Any

from web_router.constants import MCP_MSG_OVERSIZED, MCP_MSG_SAMPLES_OMITTED, MCP_MSG_TRUNCATED
from web_router.mcp.masking import render_masked
from web_router.mcp.raw_tool import MIN_PAGE_CHARS, page_end
from web_router.mcp.shaping import Record, max_response_chars
from web_router_gateway.api.registry import ApiCode, ApiError
from web_router_gateway.auth import Principal
from web_router_gateway.mcp import constants as m
from web_router_gateway.mcp.handles import KeyHandles

FETCH_RAW_TAIL: str = MCP_MSG_TRUNCATED.partition("{dropped}")[2]
_OVERSIZED_TAIL = MCP_MSG_OVERSIZED[MCP_MSG_OVERSIZED.index(" Call fetch_raw") :]
_SAMPLES_TAIL = MCP_MSG_SAMPLES_OMITTED[MCP_MSG_SAMPLES_OMITTED.index(", or fetch_raw") :]
"""The cut notes' pointers at ``fetch_raw``, which a result whose record kept no payload must not carry."""


def tail(record: Record, why: str | None, sent: object) -> str:
    """What a cut note ends with: the pointer at ``fetch_raw``, or why ``record`` kept no payload of ``sent``."""
    if record.raw is not None:
        return FETCH_RAW_TAIL
    return m.MSG_UNKEPT[why or ("none" if sent is None else "size")]


def repoint(payload: dict[str, Any], record: Record, ending: str) -> None:
    """End ``payload``'s cut note with ``ending`` in place of the library's pointers at ``fetch_raw``."""
    if isinstance(payload.get("note"), str):
        oversized = _OVERSIZED_TAIL.format(handle=record.handle)
        payload["note"] = payload["note"].replace(FETCH_RAW_TAIL, ending).replace(oversized, ending)
        if record.raw is None:  # a catalogue row's samples left out: the note's other pointer at fetch_raw
            payload["note"] = payload["note"].replace(_SAMPLES_TAIL.format(handle=record.handle), "." + ending)


async def read_raw(
    stores: tuple[KeyHandles, ...], principal: Principal, arguments: Mapping[str, Any]
) -> dict[str, Any]:
    """One page of the payload under the call's handle, in whichever of ``stores`` holds it, cut and masked off the
    event loop."""
    if unknown := sorted(set(arguments) - m.FETCH_RAW_ARGS):
        raise ApiError(ApiCode.INVALID_REQUEST, m.MSG_RAW_ARGS.format(names=", ".join(unknown)))
    offset = _page_argument(arguments, m.ARG_OFFSET, 0, sys.maxsize) or 0
    max_chars = _page_argument(arguments, m.ARG_MAX_CHARS, MIN_PAGE_CHARS, m.MAX_PAGE_CHARS)
    handle = arguments.get(m.ARG_HANDLE)
    if not isinstance(handle, str):
        raise ApiError(ApiCode.INVALID_REQUEST, m.MSG_NO_HANDLE)
    record = next(filter(None, (store.get(principal.kid, handle) for store in stores)), None)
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
