"""The MCP ``fetch_raw`` tool's schema, description and the wording of reading a cut page's text in pages.

Kept apart from :mod:`web_router.constants`, so that file stops growing; it imports the tool's tables from here.
"""

from __future__ import annotations

from typing import Any

MCP_ARG_HANDLE = "handle"
MCP_ARG_MAX_CHARS = "max_chars"
MCP_ARG_TEXT = "text"

MCP_FETCH_RAW_PROPERTIES: dict[str, dict[str, Any]] = {
    MCP_ARG_HANDLE: {"type": "string", "description": "The handle an earlier result carried."},
    "offset": {"type": "integer", "minimum": 0},
    MCP_ARG_MAX_CHARS: {"type": "integer", "minimum": 6},
    MCP_ARG_TEXT: {"type": "boolean"},
}

MCP_DESC_FETCH_RAW = (
    "The backend's payload for a handle, for the rest of a cut result; may be very large. "
    "offset/max_chars page it; text=true pages a read's text. Browser session URLs and keys are redacted."
)

MCP_TEXT_PAGE_MAX_CHARS = 20_000
"""The most text one ``fetch_raw(text=true)`` page returns, whatever ``max_chars`` asks: a page is read in turns."""

MCP_TEXT_PAGE_HEADER = "# {url}\n\n{content}"
"""One page of a read of several, in the joined text ``text=true`` pages: its URL, then its content."""

MCP_MSG_CONTINUE_TEXT = "Cut to fit. fetch_raw with this handle, text=true and offset={offset} continues the page text."
"""The note on a cut page: where its text stopped, so the next read starts there and repeats nothing."""

MCP_MSG_TEXT_PAGES = "Cut to fit.{dropped} fetch_raw with this handle and text=true pages the documents' full text."
"""The note on a cut read of several pages: their text, joined under their URLs, is what ``text=true`` pages."""

MCP_MSG_TEXT_PAGE = "Characters {start}-{end} of {total} of the page text."
"""Where a page of a read page's text sits."""

MCP_MSG_TEXT_NEXT_PAGE = " Call fetch_raw with handle {handle!r}, text=true and offset {next_offset} for the next page."

MCP_MSG_NO_TEXT = "Handle {handle!r} is not a page read with extract, so it has no page text; call without text."

MCP_MSG_TEXT_NOT_BOOLEAN = "fetch_raw's {name!r} must be true or false, not {value!r}."

MCP_MSG_TEXT_MOVED = (
    "A credential was added or changed since this page text was read, and masking it moved the text, so offset "
    "{offset} no longer points where it did. Call fetch_raw with handle {handle!r}, text=true and offset {restart}: "
    "the text before it is unchanged."
)
"""The refusal of an offset counted before a credential loaded since was masked out of the text ahead of it."""

MCP_VIEW_OVERHEAD_CHARS = 1_200
"""Room a read's result keeps for everything but the page's text when it carries the parts that answer the prompt."""

MCP_VIEW_CHUNK_CHARS = 800
"""The size of the parts a long page is scored in."""

MCP_VIEW_LEAD_CHARS = 1_500
"""How much of a long page's opening a relevant view always keeps, for context."""

MCP_VIEW_GAP = (
    "\n\n[... {skipped} characters skipped; fetch_raw with this handle, text=true and offset={offset} reads from here "
    "...]\n\n"
)
"""What stands in for a skipped part of a long page: its size and where ``fetch_raw(text=true)`` reads it from."""

MCP_VIEW_STOP_WORDS = frozenset(
    [
        "the",
        "and",
        "for",
        "with",
        "from",
        "that",
        "this",
        "what",
        "which",
        "who",
        "whom",
        "when",
        "where",
        "how",
        "are",
        "was",
        "were",
        "has",
        "have",
        "had",
        "not",
        "but",
        "all",
        "any",
        "each",
        "its",
        "into",
        "than",
        "then",
        "them",
        "they",
        "their",
        "there",
        "these",
        "those",
        "per",
        "via",
        "about",
        "over",
        "under",
        "between",
        "page",
        "site",
        "web",
        "find",
        "list",
        "give",
        "show",
        "tell",
        "extract",
        "return",
        "search",
        "look",
        "out",
        "use",
        "using",
        "get",
        "read",
        "open",
        "please",
        "also",
        "only",
        "such",
    ]
)
"""Words a request uses that say nothing about which part of a page answers it."""

MCP_MSG_RELEVANT_VIEW = (
    "The page was long: this is its opening and the parts that match the request. Each skipped part gives the offset "
    "fetch_raw with this handle and text=true reads it from."
)
"""The note on a ``web_run`` read that carries a long page's relevant parts in place of only its start."""
