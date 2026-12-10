"""Bay policy checks on an MCP tool call: its name and arguments before it runs, its rendered result after.

The library's own checks are skipped inside the call (:func:`web_router.bay.handled`), so nothing is checked twice.
"""

from __future__ import annotations

import functools
import json
from collections.abc import Mapping
from typing import Any

from web_router.bay import Bay, acheck_data, ask_query, bay_from_env
from web_router.constants_bay import (
    BAY_CALLER_MCP,
    BAY_PAGE_FIELD,
    BAY_PRODUCT,
    BAY_PRODUCT_OTHER,
    MSG_BAY_PAGE_REMOVED,
)
from web_router.mcp.shaping import render


def _product(tool: str) -> str:
    return BAY_PRODUCT.get(tool, BAY_PRODUCT_OTHER)


@functools.cache
def _bay() -> Bay | None:
    return bay_from_env(BAY_CALLER_MCP)


async def check_arguments(name: str, arguments: Mapping[str, Any]) -> str | None:
    """:func:`~web_router.bay.ask_query` about a tool call, or ``None`` when Bay is off."""
    bay = _bay()
    if bay is None:
        return None
    return await ask_query(bay, _product(name), {"tool": name, "arguments": dict(arguments)})


async def checked_output(name: str, request_id: str | None, text: str, page: str | None) -> tuple[str, str | None]:
    """The rendered result ``text`` without the items Bay denied, and a browser tool's ``page`` text, or a notice."""
    bay = _bay()
    if bay is None or request_id is None or not isinstance(data := json.loads(text), dict):
        return text, page
    sent = data if page is None else {**data, BAY_PAGE_FIELD: [{"content": page}]}
    checked = await acheck_data(bay, _product(name), request_id, sent)
    if checked is None:
        return text, page
    pages = checked.pop(BAY_PAGE_FIELD, None)
    return render(checked), page if pages or page is None else MSG_BAY_PAGE_REMOVED
