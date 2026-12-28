"""One page of a long text, as ``fetch_raw`` returns it: its size once sent, and where the next one starts."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from web_router.constants_mcp_context import MCP_MSG_RAW_BAD_PAGE, MCP_MSG_RAW_PAST_END
from web_router.mcp.handles import Record

# What one character costs once it is a JSON string: a quote or a backslash is escaped, a control character too
# (\n, \t, ... or \u00XX). Every other character, non-ASCII included, is sent as it is (`ensure_ascii=False`).
_ESCAPED = {'"': 2, "\\": 2, "\b": 2, "\f": 2, "\n": 2, "\r": 2, "\t": 2}
_CONTROL_ESCAPED = 6
MIN_PAGE_CHARS = max(_CONTROL_ESCAPED, *_ESCAPED.values())
"""The smallest ``max_chars``: what one character can cost, so a page's first character always fits the size asked."""


def page_argument(arguments: Mapping[str, Any], name: str, *, minimum: int) -> int | None:
    value: object = arguments.get(name)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(MCP_MSG_RAW_BAD_PAGE.format(name=name, minimum=minimum, value=value))
    return value


def page_end(text: str, offset: int, max_chars: int) -> int:
    """Where a page from ``offset`` ends so that, sent as a JSON string, it takes at most ``max_chars`` characters.

    The page is a slice of JSON sent inside JSON, so its quotes, backslashes and line breaks are escaped a second time
    on the way out: 8,000 characters of a page of line breaks would arrive as 16,000, past the cut the page exists to
    get under. ``max_chars`` is at least :data:`MIN_PAGE_CHARS`, so a page always holds its first character within
    the size asked, and reading the next page always moves forward.
    """
    end, size = offset, 0
    while end < len(text):
        char = text[end]
        cost = _ESCAPED.get(char, _CONTROL_ESCAPED if char < " " else 1)
        if size + cost > max_chars and end > offset:
            break
        size += cost
        end += 1
    return end


def page_of(record: Record, text: str, offset: int, max_chars: int, *, says: str, says_next: str) -> dict[str, Any]:
    """The page of ``record``'s ``text`` from ``offset``; ``says`` words its place in the note, ``says_next`` the next.

    Raises:
        ValueError: for an offset past the end.
    """
    total = len(text)
    if offset >= total:
        raise ValueError(MCP_MSG_RAW_PAST_END.format(offset=offset, handle=record.handle, total=total))
    end = page_end(text, offset, max_chars)
    note = says.format(start=offset, end=end, total=total)
    paged: dict[str, Any] = {"handle": record.handle, "tool": record.tool, "page": text[offset:end], "offset": offset}
    if end < total:
        note += says_next.format(handle=record.handle, next_offset=end)
        paged["next_offset"] = end
    return {**paged, "total_chars": total, "note": note}
