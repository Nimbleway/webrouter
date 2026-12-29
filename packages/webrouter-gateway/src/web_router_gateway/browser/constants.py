"""The fixed limits and messages of browser sessions."""

from __future__ import annotations

from web_router.constants import MCP_BROWSER_SNAPSHOT_MAX_CHARS_LIMIT
from web_router_gateway.browser_worker.constants import ACTION_GRACE_SECONDS, RELEASE_SECONDS, SETTLE_SECONDS

SESSION_MINUTES = 10
"""The longest a session lives, counted from just before its hold is taken. The vendor is sent it as its own limit."""
SECONDS_PER_MINUTE = 60
SESSION_SECONDS = SESSION_MINUTES * SECONDS_PER_MINUTE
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
"""How long an open looks for a free worker, checked only once each was asked. Workers that hang can hold it up to the
library's own limit of 90 s for an open, which then ends it, free of charge."""
WORKER_RETRY_SECONDS = 0.5
"""How long to leave the workers alone when none was free."""
WORKER_CONNECT_SECONDS = 2.0
WORKER_IDLE_SECONDS = 2.0
"""How long an idle connection is used again: less than the 5 s a worker keeps it, so no action meets its end."""
WORKER_OPEN_SECONDS = 30.0
WORKER_CLOSE_SECONDS = RELEASE_SECONDS + 5
WORKER_GRACE_SECONDS = ACTION_GRACE_SECONDS + 2 * SETTLE_SECONDS + RELEASE_SECONDS + 5
"""What a worker may take beyond an action's own timeout: it checks where the page is, before a goto and after any
action, and closes a stuck browser."""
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
MSG_ONE_SESSION = "this key already has the browser session {id}; use it, or close it to open another"
MSG_BETWEEN = "this key's browser session is still opening or ending; try again in a few seconds"
MSG_NOT_OPEN = "no open browser session of this key has that id; open one with browser_open"
MSG_TEAM_FULL = "this key's team has as many browser sessions open as it may; close one, or retry shortly"
MSG_WORKER_LOST = "the browser stopped answering."
MSG_LARGE_ANSWER = f"the page is too large: its answer passes {MAX_WORKER_ANSWER >> 20} MB"
MSG_ADDRESS_REFUSED = "{tool} refused: {reason}. Nothing from that address was read."
MSG_BAD_CERTIFICATES = "browser.workers.certificates: cannot use {folder} ({reason}). It must hold {names}."
LOG_NO_END = "the browser worker %s did not confirm a session's end: %s"
LOG_WORKER_LOST = "lost a session on the browser worker %s: %s"
LOG_NO_WORKER = "no browser worker took a session within %.0f s: %r"
NOT_ANSWERED = "had not answered yet"
MSG_OPEN_REFUSED = "the vendor refused to open a browser session"
MSG_OPEN_FAILED = "the vendor did not open a browser session; the full price of one is charged, since it may have"
MSG_UNUSABLE = "the vendor opened a browser session that could not be used; it is charged as any session"
