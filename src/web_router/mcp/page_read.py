"""A read of pages, stored and shaped so the offsets it gives match the text ``fetch_raw(text=true)`` pages.

Credentials are masked in each page's text and URL first, once: a mask can be shorter or longer than what it covers,
so an offset counted before masking would point at another place in the masked text.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from web_router.constants import MCP_TOOL_EXTRACT
from web_router.constants_fetch_raw import MCP_MSG_NO_ADDRESSES
from web_router.constants_mcp_raw import MCP_MSG_RAW_HINT_ADDRESSES
from web_router.mcp.handles import Record
from web_router.mcp.masking import configured_stamp, mask_configured
from web_router.mcp.page_links import pages_without_addresses
from web_router.mcp.shaping import result_budget
from web_router.mcp.shaping_cache import whole_of
from web_router.mcp.shaping_extract import document_text, shape_extract
from web_router.types import ExtractResponse


def shape_read(
    keep: Callable[..., Record],
    tool: str,
    response: ExtractResponse,
    *,
    raw: Any = None,
    text_pages: bool = True,
    addresses: bool = True,
) -> dict[str, Any]:
    """``response`` shaped to fit, its page text and its payload (``raw`` when given) stored by ``keep``.

    ``text_pages`` off keeps ``text=true`` out of a cut result's note, for a server whose ``fetch_raw`` has none.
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
    shaped = shape_extract(masked, record.handle, budget=budget, text_pages=text_pages)
    if addresses or not shaped["truncated"] or (plain := pages_without_addresses(masked)) == masked:
        return shaped
    record.text = document_text(plain)
    note = MCP_MSG_NO_ADDRESSES + MCP_MSG_RAW_HINT_ADDRESSES
    return shape_extract(plain, record.handle, budget=budget, note=note, text_pages=text_pages)
