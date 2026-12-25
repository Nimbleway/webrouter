"""The fixed limits and messages of browser sessions."""

from __future__ import annotations

SESSION_MINUTES = 10
"""The longest a session lives, counted from just before its hold is taken. The vendor is sent it as its own limit."""
IDLE_SECONDS = 300.0
"""How long a session may go without an action before it is closed."""
CHECK_SECONDS = 1.0
"""How often an open session's age, idle time and page are checked."""
STOP_SECONDS = 10.0
"""How long a stop waits for every session to be released and settled."""

PRICED_METHOD = "open_browser"
"""What the price list calls one minute of a session."""

CAPTCHA_VENDORS = ("browserbase", "hyperbrowser")
"""The vendors a session that solves CAPTCHAs may open on. Steel bills each solve, so no hold could cover them all."""

MSG_NO_SOLVER = (
    "no browser vendor that solves CAPTCHAs here (Browserbase, Hyperbrowser) is one this key can use; "
    "open the session without solve_captchas"
)
MSG_NO_VENDOR = "no browser vendor in gateway.yaml's browser.vendors is one this key can use"
MSG_ONE_SESSION = "this key already has a browser session; close it, or wait for it to end"
MSG_NOT_OPEN = "no open browser session of this key has that id; open one with browser_open"
MSG_OPEN_REFUSED = "the vendor refused to open a browser session; nothing is charged"
MSG_OPEN_FAILED = "the vendor did not open a browser session; the full price of one is charged, since it may have"
