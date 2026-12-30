"""A read of pages, stored and shaped so the offsets it gives match the text ``fetch_raw(text=true)`` pages.

Credentials are masked in each page's text and URL first, once: a mask can be shorter or longer than what it covers,
so an offset counted before masking would point at another place in the masked text.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from web_router.constants import MCP_TOOL_EXTRACT
from web_router.constants_fetch_raw import (
    MCP_MSG_NO_ADDRESSES,
    MCP_MSG_RELEVANT_VIEW,
    MCP_VIEW_CHUNK_CHARS,
    MCP_VIEW_OVERHEAD_CHARS,
)
from web_router.constants_mcp_raw import MCP_MSG_RAW_HINT_ADDRESSES, MCP_MSG_RAW_HINT_VIEW
from web_router.mcp.handles import Record
from web_router.mcp.masking import configured_stamp, mask_configured
from web_router.mcp.page_links import pages_without_addresses
from web_router.mcp.passages import relevant_view
from web_router.mcp.shaping import result_budget
from web_router.mcp.shaping_cache import whole_of
from web_router.mcp.shaping_extract import document_text, shape_extract, shown_chars
from web_router.types import ExtractResponse


def shape_read(
    keep: Callable[..., Record],
    tool: str,
    response: ExtractResponse,
    *,
    raw: Any = None,
    request: str | None = None,
    text_pages: bool = True,
    addresses: bool = True,
) -> dict[str, Any]:
    """``response`` shaped to fit, its page text and its payload (``raw`` when given) stored by ``keep``.

    With ``request``, one page too long to fit shows its opening and the parts that match it, not only its start.
    ``text_pages`` off keeps ``text=true`` out of a cut result, for a server whose ``fetch_raw`` has none: such a
    page shows its start, since every part skipped would point there.
    Without ``addresses``, pages too long to fit are shown and paged without link and image addresses.
    """
    documents = [
        document.model_copy(update={"url": mask_configured(document.url), "content": mask_configured(document.content)})
        for document in response.documents
    ]
    masked = response.model_copy(update={"documents": documents})
    record = keep(tool, raw=whole_of(response) if raw is None else raw, text=document_text(masked))
    record.text_stamp = configured_stamp()
    budget = result_budget(MCP_TOOL_EXTRACT)
    start = shape_extract(masked, record.handle, budget=budget, text_pages=text_pages)
    if request and text_pages and len(documents) == 1 and start["truncated"]:
        return _shape_view(masked, record.handle, request, budget, shown_chars(start["documents"][0])) or start
    if addresses or not start["truncated"] or (plain := pages_without_addresses(masked)) == masked:
        return start
    record.text = document_text(plain)
    note = MCP_MSG_NO_ADDRESSES + MCP_MSG_RAW_HINT_ADDRESSES
    return shape_extract(plain, record.handle, budget=budget, note=note, text_pages=text_pages)


def _shape_view(response: ExtractResponse, handle: str, request: str, budget: int, shown: int) -> dict[str, Any] | None:
    """The page's relevant view, shaped whole and marked truncated, since it leaves page text out.

    ``None`` when there is none, when it cannot fit, or when the page's start, its first ``shown`` characters, already
    has every part of it.

    A view cut to fit would lose its last part and the offset of what follows it. Its gap markers and JSON escapes
    are only counted once shaped, so a view over ``budget`` is built again from fewer parts, never cut.
    """
    document = response.documents[0]
    for limit in range(budget - MCP_VIEW_OVERHEAD_CHARS, 0, -MCP_VIEW_CHUNK_CHARS):
        view = relevant_view(document.content, request, limit, shown=shown)
        if view is None:
            return None
        viewed = response.model_copy(update={"documents": [document.model_copy(update={"content": view})]})
        shaped = shape_extract(viewed, handle, budget=budget, note=MCP_MSG_RELEVANT_VIEW + MCP_MSG_RAW_HINT_VIEW)
        if not shaped["truncated"]:
            return {**shaped, "truncated": True}
    return None
