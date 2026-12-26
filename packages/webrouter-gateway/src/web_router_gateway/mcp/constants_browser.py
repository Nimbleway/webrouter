"""What the browser tools tell an agent, where the library's own words do not fit the Gateway."""

from __future__ import annotations

from web_router.constants import (
    ENV_MCP_BROWSER_ALLOW_FILE_URLS,
    MCP_BROWSER_SNAPSHOT_MAX_CHARS,
    MCP_BROWSER_TOOLS,
    MCP_MSG_BROWSER_REFUSED_FILE,
    MCP_TOOL_BROWSER_CLOSE,
    MCP_TOOL_BROWSER_OPEN,
    MCP_TOOL_BROWSER_READ,
    MCP_TOOL_BROWSER_SNAPSHOT,
    MCP_TOOL_DESCRIPTIONS,
)
from web_router.constants_mcp_env import ENV_MCP_PRIVATE_URLS, MCP_MSG_BROWSER_REFUSED_PRIVATE
from web_router_gateway.browser.constants import IDLE_SECONDS, MAX_PAGE_TEXT, WAITING_SECONDS

TOOL_BROWSER_STATUS = "browser_status"
TOOL_REQUEST_TAKEOVER = "browser_request_takeover"
BROWSER_TOOLS = (*MCP_BROWSER_TOOLS, TOOL_BROWSER_STATUS, TOOL_REQUEST_TAKEOVER)
"""The library's tools, and the Gateway's own: a read of a session, and the request that a person take it over."""
BROWSER_CONTROL, BROWSER_SESSIONS, BROWSER_LIVE_VIEW = "browser_control", "browser_sessions", "browser_live_view"
"""What passes control, lists the sessions and makes a live view's link, over REST only: they are for the caller's own
backend, never for the agent."""

BROWSER_DESCRIPTIONS = {
    **{name: MCP_TOOL_DESCRIPTIONS[name] for name in MCP_BROWSER_TOOLS},
    MCP_TOOL_BROWSER_OPEN: (
        "Open a browser and return its session_id, for a page that needs clicks, typing or JavaScript. For a "
        "page that only has to be read, use a cheaper tool. Billed to your key by the minute, rounded up, until it is "
        f"closed; it closes itself after {IDLE_SECONDS / 60:g} minutes without an action, or {{minutes}} "
        "minutes after it opened. A key holds one at a time unless the operator allows more."
    ),
    MCP_TOOL_BROWSER_SNAPSHOT: MCP_TOOL_DESCRIPTIONS[MCP_TOOL_BROWSER_SNAPSHOT].format(
        max_chars=MCP_BROWSER_SNAPSHOT_MAX_CHARS
    ),
    MCP_TOOL_BROWSER_READ: (
        "Read the page as it is now, as text or live HTML, shaped like an `extract` result; `fetch_raw` with its "
        f"handle returns what was read, up to {MAX_PAGE_TEXT:,} characters."
    ),
    MCP_TOOL_BROWSER_CLOSE: (
        "End your browser session and stop paying for it. Call it as soon as you are done with the session."
    ),
    TOOL_BROWSER_STATUS: (
        "Where your browser session stands: its state, who controls the page, the seconds it may still live "
        f"at most and what it has cost so far. Free, and not an action: a session left without one "
        f"for {IDLE_SECONDS / 60:g} minutes still closes."
    ),
    TOOL_REQUEST_TAKEOVER: (
        "Ask for a person to take over your browser session, for a step only they can do. You lose control at once: "
        "until browser_status says that control is back with the agent, every other call but browser_close is "
        "refused. Then take a new browser_snapshot, since the page may have changed. Control also comes back when "
        f"nobody came within {WAITING_SECONDS / 60:g} minutes. The session's minutes are billed meanwhile, and "
        "it does not close for want of an action."
    ),
}

ARG_TO = "to"
ARG_SOLVE_CAPTCHAS = "solve_captchas"
SOLVE_DESCRIPTION = (
    "Have the vendor solve the CAPTCHAs the session meets. Set it only when a page needs it: it adds ${usd:g} to the "
    "session's price, even when no CAPTCHA appears, and the session then opens pages only on: {sites} (and their "
    "subdomains)."
)

MSG_OPENED = (
    f"Billed by the minute until browser_close ends it. It closes itself after {IDLE_SECONDS / 60:g} minutes without "
    f"an action, or {{minutes}} minutes after it opened."
)
MSG_ASKED = "Waiting for a person to take over. browser_status tells when control is back with the agent."
MSG_BAD_HOLDER = "'to' must be person or agent"
MSG_UNCONFIRMED = "The vendor did not confirm the end of the session, so all that was held for it is charged."
MAX_SCREENSHOT_BYTES = 8 << 20
"""The largest image an answer carries: a page made for it can draw one of 60 MB, copied several times on its way."""
MSG_LARGE_SCREENSHOT = (
    f"The screenshot is over {MAX_SCREENSHOT_BYTES >> 20} MB, the most this Gateway returns. Take it without "
    "full_page, or use browser_read for the page's text."
)
MSG_BAD_TYPE = "Tool {tool!r} needs {name!r} to be of type {kind}."
MSG_BAD_SIZE = "Tool {tool!r} cannot use so large a {name!r}."
MAX_NUMBER_BITS = 64

REWORDED = {
    MCP_MSG_BROWSER_REFUSED_FILE.format(env_var=ENV_MCP_BROWSER_ALLOW_FILE_URLS): (
        "the browser tools do not open file: URLs"
    ),
    MCP_MSG_BROWSER_REFUSED_PRIVATE.format(env_var=ENV_MCP_PRIVATE_URLS): (
        "that is a loopback or private-network address, which this Gateway does not open"
    ),
}
"""The library's refusals that name an environment variable, which the Gateway does not read, in its own words."""
