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
from web_router_gateway.browser.constants import IDLE_SECONDS, MAX_PAGE_TEXT, SESSION_MINUTES

BROWSER_DESCRIPTIONS = {
    **{name: MCP_TOOL_DESCRIPTIONS[name] for name in MCP_BROWSER_TOOLS},
    MCP_TOOL_BROWSER_OPEN: (
        "Open a cloud browser and return its session_id, for a page that needs clicks, typing or JavaScript. For a "
        "page that only has to be read, use a cheaper tool. Billed to your key by the minute, rounded up, until it is "
        f"closed; it closes itself after {IDLE_SECONDS / 60:g} minutes without a call, or {SESSION_MINUTES} minutes "
        "after it opened. One at a time per key."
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
}

ARG_SOLVE_CAPTCHAS = "solve_captchas"
SOLVE_DESCRIPTION = (
    "Have the vendor solve the CAPTCHAs the session meets. Set it only when a page needs it: it adds ${usd:g} to the "
    "session's price, even when no CAPTCHA appears, and the session then opens pages only on: {sites} (and their "
    "subdomains)."
)

MSG_OPENED = (
    f"Billed by the minute until browser_close ends it. It closes itself after {IDLE_SECONDS / 60:g} minutes without a "
    f"call, or {SESSION_MINUTES} minutes after it opened."
)
MSG_UNCONFIRMED = "The vendor did not confirm the end of the session, so its full price is charged."
MSG_UNRECORDED = "The Gateway could not record the charge, so the session's full price may be charged later."
MAX_SCREENSHOT_BYTES = 8 << 20
"""The largest image an answer carries: a page made for it can draw one of 60 MB, copied several times on its way."""
MSG_LARGE_SCREENSHOT = (
    f"The screenshot is over {MAX_SCREENSHOT_BYTES >> 20} MB, the most this Gateway returns. Take it without "
    "full_page, or use browser_read for the page's text."
)
MSG_ENDED = (
    "This browser session ended before the tool finished, so there is no answer. What the tool did on the page may "
    "have taken effect. Open another session with browser_open."
)
MSG_BAD_TYPE = "Tool {tool!r} needs {name!r} to be a usable value of type {kind}."

REWORDED = {
    MCP_MSG_BROWSER_REFUSED_FILE.format(env_var=ENV_MCP_BROWSER_ALLOW_FILE_URLS): (
        "the browser tools do not open file: URLs"
    ),
    MCP_MSG_BROWSER_REFUSED_PRIVATE.format(env_var=ENV_MCP_PRIVATE_URLS): (
        "that is a loopback or private-network address, which this Gateway does not open"
    ),
}
"""The library's refusals that name an environment variable, which the Gateway does not read, in its own words."""
