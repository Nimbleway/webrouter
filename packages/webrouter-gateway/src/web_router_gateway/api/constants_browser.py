"""Paths, answer fields and messages of the browser session routes."""

from __future__ import annotations

import re

from web_router.constants import MCP_BROWSER_TOOLS, MCP_TOOL_BROWSER_CLOSE, MCP_TOOL_BROWSER_OPEN
from web_router_gateway.api.constants import API_PREFIX
from web_router_gateway.mcp.constants_browser import (
    BROWSER_CONTROL,
    BROWSER_LIVE_VIEW,
    BROWSER_SESSIONS,
    TOOL_BROWSER_STATUS,
    TOOL_REQUEST_TAKEOVER,
)

SESSIONS_PATH = API_PREFIX + "/browser/sessions"
SESSION_PATH = SESSIONS_PATH + "/{session_id}"
ACTION_PATH = SESSION_PATH + "/{action}"
REQUEST_TAKEOVER_PATH = SESSION_PATH + "/request-takeover"
CONTROL_PATH = SESSION_PATH + "/control"
LIVE_VIEW_PATH = SESSION_PATH + "/live-view"
LIVE_VIEW_SOCKET_PATH = API_PREFIX + "/browser/live-view"
VIEWER_FILES = {
    LIVE_VIEW_SOCKET_PATH: ("index.html", "text/html"),
    f"{LIVE_VIEW_SOCKET_PATH}/viewer.css": ("viewer.css", "text/css"),
    f"{LIVE_VIEW_SOCKET_PATH}/viewer.js": ("viewer.js", "text/javascript"),
    f"{LIVE_VIEW_SOCKET_PATH}/inputs.js": ("inputs.js", "text/javascript"),
}
"""The page a person opens a link on, by the path of each of its files. The page is where its WebSocket is."""

ACTIONS = {
    name.removeprefix("browser_"): name
    for name in MCP_BROWSER_TOOLS
    if name not in (MCP_TOOL_BROWSER_OPEN, MCP_TOOL_BROWSER_CLOSE)
}
"""The tool behind each action a session's path can end in."""

REST_NAMES = {
    MCP_TOOL_BROWSER_OPEN: f"POST {SESSIONS_PATH}",
    MCP_TOOL_BROWSER_CLOSE: f"DELETE {SESSION_PATH}",
    TOOL_BROWSER_STATUS: f"GET {SESSION_PATH}",
    TOOL_REQUEST_TAKEOVER: f"POST {REQUEST_TAKEOVER_PATH}",
    BROWSER_CONTROL: f"POST {CONTROL_PATH}",
    BROWSER_SESSIONS: f"GET {SESSIONS_PATH}",
    BROWSER_LIVE_VIEW: f"POST {LIVE_VIEW_PATH}",
    **{tool: action for action, tool in ACTIONS.items()},
}
"""What a REST caller calls each tool that a message or a note names."""

DOCUMENT, NOTE, PNG, TREE = "document", "note", "png", "tree"
"""The answer's own fields: the page read, what was done otherwise than asked, the screenshot, and the snapshot."""

STATE, SECONDS_LEFT, COST_USD = "state", "seconds_left", "cost_usd"
"""Where a session stands, the most it may still live, and what it would be charged if it ended now."""
CONTROL, TAKEOVER = "control", "takeover"
"""Who controls the page, and what became of the agent's last request for a person."""
SESSIONS, CODE, TOKEN = "sessions", "code", "token"
"""The sessions a key may take over, what a live view's link holds, and what opening it returns."""
FIRST_MESSAGE_SECONDS = 10.0
"""How long a live view's connection may take to say which link it opens."""
MOST_UNOPENED = 100
"""How many connections may be about to say it. They need no key, so a further one is refused."""
CLOSE_SECONDS = 5.0
"""How long the end of a live view waits for a person's connection to take it."""
CLOSE_DONE, CLOSE_NOT_TEXT, CLOSE_BAD_LINK, CLOSE_TOO_SLOW = 1000, 1003, 1008, 1013
CLOSE_OVER, CLOSE_NOT_HANDED_OVER = 4001, 4002
"""A live view's close codes: the person handed the page back; they sent what is not text; the link was opened before,
is too old or never was one; their connection took no picture for too long; they no longer have the page; and the page
did not stop for them. After the fourth and the last they may try again."""
OPEN, CLOSING, CLOSED = "open", "closing", "closed"
"""The states a session is told in: ``closed`` only by the close itself."""

ALSO_FROM_FETCH_RAW = ", also from fetch_raw"
"""What the library's note on a page past the text limit says of a tool REST does not have."""

MSG_SESSION_IN_PATH = "the path names the session; leave session_id out of the body"


_TOOL = f"(?:{'|'.join(REST_NAMES)})"
_NAMED = re.compile(
    rf"""Tool '{_TOOL}'|(?<!\w)(['"])(?:\\.|(?!\1)[^\\])*\\?(?:\1|$)|(?<![\w/?&=#.-]){_TOOL}(?!\w)""", re.DOTALL
)
"""A tool the text itself names, or a quoted value, whose words are the caller's or the page's own."""


def reworded(text: str) -> str:
    """``text`` with each tool it names as REST calls it, and each value it quotes left alone."""

    def named(match: re.Match[str]) -> str:
        return match[0] if match[1] else re.sub(_TOOL, lambda tool: REST_NAMES[tool[0]], match[0])

    return _NAMED.sub(named, text)
