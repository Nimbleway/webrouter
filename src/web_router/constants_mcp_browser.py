"""What an MCP browser tool says when its server limits the text of a page."""

from __future__ import annotations

MCP_MSG_BROWSER_TEXT_CUT = " [cut here: over the text limit of this server]"
"""Ends a page's text, title or address that passed the limit a server set on its browser sessions."""
MCP_MSG_BROWSER_READ_CUT_RAW = ", also from fetch_raw"
"""What the note below adds for a caller who can call ``fetch_raw``."""
MCP_MSG_BROWSER_READ_CUT = (
    f"The page holds more text than this server reads at once, so its end is missing{MCP_MSG_BROWSER_READ_CUT_RAW}."
)
"""Added to a read whose page passed that limit, since the note about ``fetch_raw`` cannot know it."""
MCP_MSG_BROWSER_READ_ALL = "returns it all"
"""Not used here any more; kept for code that imports it."""
MCP_MSG_BROWSER_READ_MORE = "returns more of it"
"""Not used here any more; kept for code that imports it."""
