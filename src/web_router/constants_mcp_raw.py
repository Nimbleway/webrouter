"""Where a shaped MCP result says ``fetch_raw`` has the rest, and what it says to a caller who cannot call it."""

from __future__ import annotations

MCP_MSG_RAW_HINT = " fetch_raw with this handle returns it all."
"""Where a cut result says the rest is."""

MCP_MSG_RAW_HINT_MORE = " fetch_raw with this handle returns more of it."
"""Not used here; the Gateway says it for a page read cut at its text limit."""

MCP_MSG_RAW_HINT_OVERSIZED = " Call fetch_raw with handle {handle!r} for the backend's untouched payload."
"""Where a field left out whole says it is."""

MCP_MSG_RAW_HINT_SAMPLES = ", or fetch_raw with handle {handle!r} for the backend's untouched payload"
"""The second place a catalogue page says its left-out samples are; the first is another tool."""

MCP_MSG_RAW_HINT_DATA_API = " fetch_raw with handle {handle!r} returns the whole of it."
"""Where a cut data API answer says the rest is."""

MCP_MSG_RAW_HINT_BINARY = " fetch_raw on handle {handle!r} returns them in content, URL-safe base64."
"""Where a data API's binary answer says its bytes are."""

MCP_MSG_RAW_HINT_CONTINUE_TEXT = " fetch_raw with this handle, text=true and offset={offset} continues the page text."
"""Where a cut page's text stopped, so the next read starts there and repeats nothing."""

MCP_MSG_RAW_HINT_TEXT_PAGES = " fetch_raw with this handle and text=true pages the documents' full text."
"""Where the rest of a cut read of several pages is: their text, joined under their URLs."""

MCP_MSG_RAW_HINT_VIEW = " Each skipped part gives the offset fetch_raw with this handle and text=true reads it from."
"""Where a long page shown in parts says the skipped ones are."""

MCP_MSG_RAW_HINT_GAP = "; fetch_raw with this handle, text=true and offset={offset} reads from here"
"""Where each skipped part of such a page is: in its text, so a result carries one per gap."""

MCP_MSG_RAW_HINT_ADDRESSES = " fetch_raw with this handle and without text has them."
"""Where a page shown without its link addresses says they are."""

MCP_MSG_RAW_HINTS = (
    MCP_MSG_RAW_HINT,
    MCP_MSG_RAW_HINT_OVERSIZED,
    MCP_MSG_RAW_HINT_DATA_API,
    MCP_MSG_RAW_HINT_BINARY,
    MCP_MSG_RAW_HINT_CONTINUE_TEXT,
    MCP_MSG_RAW_HINT_TEXT_PAGES,
    MCP_MSG_RAW_HINT_VIEW,
    MCP_MSG_RAW_HINT_ADDRESSES,
)
"""Every pointer to fetch_raw that is the only way to the rest of a result."""

MCP_MSG_RAW_NOT_SERVED = " This server cannot return the rest."
"""Said once in place of :data:`MCP_MSG_RAW_HINTS`, so an agent is not sent to a tool it cannot call. Swapped in after
the result was fitted to its size cap, so it is never longer than any of them."""
