"""An extract response cut to fit, and the text ``fetch_raw`` pages for the rest of it."""

from __future__ import annotations

from typing import Any

from web_router.constants import MCP_TRUNCATION_MARKER
from web_router.constants_fetch_raw import MCP_TEXT_PAGE_HEADER
from web_router.constants_mcp_raw import MCP_MSG_RAW_HINT_CONTINUE_TEXT, MCP_MSG_RAW_HINT_TEXT_PAGES
from web_router.mcp.shaping import compact
from web_router.mcp.shaping_cache import cache_fields
from web_router.mcp.shaping_cost import cost_fields
from web_router.mcp.shaping_fit import _fit
from web_router.types import ExtractResponse


def shape_extract(
    response: ExtractResponse, handle: str, *, budget: int, note: str = "", text_pages: bool = False
) -> dict[str, Any]:
    """An extract response, cut to fit. Failures are kept whole -- they are short and they matter.

    ``note`` is said of the read itself, cut or not, and counts against the budget. With ``text_pages``, a cut
    result's note says how ``fetch_raw(text=true)`` reads on; the Gateway's ``fetch_raw`` has no ``text``, so it keeps
    the plain note.
    """
    documents = [
        compact(
            {
                "url": document.url,
                "title": document.title,
                "format": document.format,
                "status_code": document.status_code,
                "content": document.content,
                "data_apis": [match.brief() for match in document.data_apis],
                **cache_fields(document),
            }
        )
        for document in response.documents
    ]
    payload = compact(
        {
            "provider": response.provider,
            "document_count": len(response.documents),
            "documents": documents,
            "failures": [{"url": failure.url, "error": failure.error} for failure in response.failures],
            **cost_fields(response),
        }
    )
    single = len(documents) == 1

    def text_hint() -> str:
        if not single:
            return MCP_MSG_RAW_HINT_TEXT_PAGES
        return MCP_MSG_RAW_HINT_CONTINUE_TEXT.format(offset=shown_chars(documents[0]))

    hint = text_hint if text_pages else None
    return _fit(payload, documents, ("content",), handle=handle, budget=budget, extra_note=note, raw_hint=hint)


def document_text(response: ExtractResponse) -> str:
    """The text ``fetch_raw`` pages for a read: one page's content as it is, several joined under their URLs."""
    if len(response.documents) == 1:
        return response.documents[0].content
    return "\n\n".join(MCP_TEXT_PAGE_HEADER.format(url=d.url, content=d.content) for d in response.documents)


def shown_chars(kept: dict[str, Any]) -> int:
    """How many of a page's first characters its cut document still shows."""
    return len(kept.get("content", "").removesuffix(MCP_TRUNCATION_MARKER))
