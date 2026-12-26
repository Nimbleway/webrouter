"""The fixed limits and messages of browser sessions."""

from __future__ import annotations

from web_router.constants import MCP_BROWSER_SNAPSHOT_MAX_CHARS_LIMIT
from web_router_gateway.browser_worker.constants import ACTION_GRACE_SECONDS, RELEASE_SECONDS, SETTLE_SECONDS

SECONDS_PER_MINUTE = 60
BLOCK_MINUTES = 5
"""How many minutes of a worker's session are held at a time. A vendor's is held whole, since it may bill for it all."""
EXTEND_SECONDS = 120.0
"""How long before the minutes held run out the next ones are held, so a refusal leaves the agent time to finish."""
EXTEND_RETRY_SECONDS = 15.0
"""How long after a refusal the next minutes are asked for again: a budget may have been freed or raised."""
IDLE_SECONDS = 300.0
"""How long a session may go without an action before it is closed."""
CHECK_SECONDS = 1.0
"""How often an open session's age, idle time and page are checked."""
STOP_SECONDS = 10.0
"""How long a stop waits for every session to be released and settled."""
MAX_PAGE_TEXT = MCP_BROWSER_SNAPSHOT_MAX_CHARS_LIMIT
"""The most text of a page one answer is made from, so the longest snapshot still fits.

Searching it for secrets holds up every other caller, for about 50 ms when the text is the slowest to search and the
Gateway has a few keys.
"""

WORKER_WAIT_SECONDS = 10.0
"""How long an open looks for a free worker. With one last open and its release it stays under the library's 90 s."""
WORKER_RETRY_SECONDS = 0.5
"""How long to leave the workers alone when none was free."""
WORKER_CONNECT_SECONDS = 2.0
WORKER_IDLE_SECONDS = 2.0
"""How long an idle connection is used again: less than the 5 s a worker keeps it, so no action meets its end."""
WORKER_OPEN_SECONDS = 30.0
WORKER_CLOSE_SECONDS = RELEASE_SECONDS + 5
WORKER_GRACE_SECONDS = ACTION_GRACE_SECONDS + SETTLE_SECONDS + RELEASE_SECONDS + 5
"""What a worker may take beyond an action's own timeout: it checks where the page went, or closes a stuck browser."""
MAX_WORKER_ANSWER = 64 << 20
"""The largest answer read from a worker, in bytes: past every page or image an agent is given."""
MAX_WORKER_ERROR_ANSWER = 4 << 20
"""The largest error read as one, in bytes. A worker's may quote a call's URL twice, and a call holds 1 MB at most."""
MAX_WORKER_ERROR = 500
"""The most characters of a worker's error that reach an answer or the log."""

PRICED_METHOD = "open_browser"
"""What the price list calls one minute of a session."""

CAPTCHA_VENDORS = ("browserbase", "hyperbrowser")
"""The vendors a session that solves CAPTCHAs may open on. Steel bills each solve, so no hold could cover them all."""

MSG_NO_SOLVER = (
    "no browser vendor that solves CAPTCHAs here (Browserbase, Hyperbrowser) is one this key can use; "
    "open the session without solve_captchas"
)
MSG_NO_VENDOR = "no browser vendor in gateway.yaml's browser.vendors is one this key can use"
MSG_KEY_CAP = "this key may open no more browser sessions while it has {ids}; use one it has, or close one first"
MSG_BETWEEN = "this key's browser session is still opening or ending; try again in a few seconds"
MSG_NOT_OPEN = "no open browser session of this key has that id; open one with browser_open"
MSG_TEAM_FULL = "this key's team has as many browser sessions open as it may; close one, or retry shortly"
MSG_WORKER_LOST = "the browser stopped answering."
MSG_LARGE_ANSWER = f"the page is too large: its answer passes {MAX_WORKER_ANSWER >> 20} MB"
MSG_ADDRESS_REFUSED = "{tool} refused: {reason}. Nothing from that address was read."
MSG_BAD_CERTIFICATES = "browser.workers.certificates: cannot use {folder} ({reason}). It must hold {names}."
MSG_NOT_EXTENDED = (
    "No budget could be held for more of this session, so it ends in {seconds} seconds. Finish what you need now."
)
LOG_NOT_EXTENDED = "could not hold the next minutes of a browser session (%s); it ends in %d s unless they can be"
LOG_NO_END = "the browser worker %s did not confirm a session's end: %s"
LOG_WORKER_LOST = "lost a session on the browser worker %s: %s"
LOG_NO_WORKER = "no browser worker took a session within %g s: %r"
MSG_OPEN_REFUSED = "the vendor refused to open a browser session"
MSG_OPEN_FAILED = "the vendor did not open a browser session; the full price of one is charged, since it may have"
