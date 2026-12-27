"""Where a shaped MCP result says ``fetch_raw`` has the rest, and what it says to a caller who cannot call it."""

from __future__ import annotations

from web_router.constants_mcp_browser import MCP_MSG_BROWSER_READ_ALL, MCP_MSG_BROWSER_READ_MORE

MCP_MSG_RAW_HINT = f" fetch_raw with this handle {MCP_MSG_BROWSER_READ_ALL}."
"""Where a cut result says the rest is."""

MCP_MSG_RAW_HINT_MORE = f" fetch_raw with this handle {MCP_MSG_BROWSER_READ_MORE}."
"""The same for a browser session's page whose own end is missing."""

MCP_MSG_RAW_HINT_OVERSIZED = " Call fetch_raw with handle {handle!r} for the backend's untouched payload."
"""Where a field left out whole says it is."""

MCP_MSG_RAW_HINT_SAMPLES = ", or fetch_raw with handle {handle!r} for the backend's untouched payload"
"""The second place a catalogue page says its left-out samples are; the first is another tool."""

MCP_MSG_RAW_HINT_DATA_API = " fetch_raw with handle {handle!r} returns the whole of it."
"""Where a cut data API answer says the rest is."""

MCP_MSG_RAW_HINT_BINARY = " fetch_raw on handle {handle!r} returns them in content, URL-safe base64."
"""Where a data API's binary answer says its bytes are."""

MCP_MSG_RAW_HINTS = (
    MCP_MSG_RAW_HINT,
    MCP_MSG_RAW_HINT_MORE,
    MCP_MSG_RAW_HINT_OVERSIZED,
    MCP_MSG_RAW_HINT_DATA_API,
    MCP_MSG_RAW_HINT_BINARY,
)
"""Every pointer to fetch_raw that is the only way to the rest of a result."""

MCP_MSG_RAW_NOT_SERVED = " This server cannot return the rest."
"""Said once in place of :data:`MCP_MSG_RAW_HINTS`, so an agent is not sent to a tool it cannot call. Swapped in after
the result was fitted to its size cap, so it is never longer than any of them."""
