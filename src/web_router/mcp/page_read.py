"""A read of pages, stored and shaped so the offsets it gives match the text ``fetch_raw(text=true)`` pages.

Credentials are masked in each page's text and URL first, once: a mask can be shorter or longer than what it covers,
so an offset counted before masking would point at another place in the masked text.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from web_router.constants import MCP_TOOL_EXTRACT
from web_router.mcp.handles import Record
from web_router.mcp.masking import configured_stamp, mask_configured
from web_router.mcp.shaping import result_budget
from web_router.mcp.shaping_cache import whole_of
from web_router.mcp.shaping_extract import document_text, shape_extract
from web_router.types import ExtractResponse


def shape_read(
    keep: Callable[..., Record], tool: str, response: ExtractResponse, *, raw: Any = None, text_pages: bool = True
) -> dict[str, Any]:
    """``response`` shaped to fit, its page text and its payload (``raw`` when given) stored by ``keep``.

    ``text_pages`` off keeps ``text=true`` out of a cut result's note, for a server whose ``fetch_raw`` has none.
    """
    documents = [
        document.model_copy(update={"url": mask_configured(document.url), "content": mask_configured(document.content)})
        for document in response.documents
    ]
    masked = response.model_copy(update={"documents": documents})
    record = keep(tool, raw=whole_of(response) if raw is None else raw, text=document_text(masked))
    record.text_stamp = configured_stamp()
    return shape_extract(masked, record.handle, budget=result_budget(MCP_TOOL_EXTRACT), text_pages=text_pages)
