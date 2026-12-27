"""What an MCP browser tool says when its server limits the text of a page."""

from __future__ import annotations

MCP_MSG_BROWSER_TEXT_CUT = " [cut here: over the text limit of this server]"
"""Ends a page's text, title or address that passed the limit a server set on its browser sessions."""
MCP_MSG_BROWSER_READ_CUT = (
    "The page holds more text than this server reads at once, so its end is missing, also from fetch_raw."
)
"""Added to a read whose page passed that limit, since the note about ``fetch_raw`` cannot know it."""
