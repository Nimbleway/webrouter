"""What the browser worker is set to, and what it says."""

from __future__ import annotations

from pathlib import Path

from web_router.constants import ENV_MCP_BROWSER_ALLOW_FILE_URLS, MCP_MSG_BROWSER_REFUSED_FILE
from web_router.constants_mcp_env import ENV_MCP_PRIVATE_URLS, MCP_MSG_BROWSER_REFUSED_PRIVATE

WORKER_PROG = "webrouter-browser-worker"
EXIT_REFUSED = 2

ENV_PROXY = "WEB_ROUTER_BROWSER_PROXY"
PROXY_SCHEME = "http"
PROXY_REFUSED_STATUS = 407
PROXY_ERROR_HEADER = "x-smokescreen-error"
"""On every answer the proxy writes itself. It takes the header off a site's answer that it passes on."""

WORKER_HOST = "0.0.0.0"  # the network it is on holds one worker, the proxy and the Gateway
WORKER_PORT = 9443
TLS_DIR = Path("/run/webrouter-tls")
TLS_CA, TLS_CERT, TLS_KEY = "ca.crt", "tls.crt", "tls.key"

PROVIDER_LOCAL = "local"
SWITCH_PROXY = "proxy-server"
FIXED_SWITCHES: dict[str, str | bool] = {
    "proxy-bypass-list": "<-loopback>",  # Chromium leaves the proxy out for loopback otherwise
    "webrtc-ip-handling-policy": "disable_non_proxied_udp",
    "disable-background-networking": True,  # fewer calls that no page asked for
    "disable-component-update": True,
    # A site that speaks only HTTP would otherwise get a warning no agent can click away; the other is a clock check.
    "disable-features": "HttpsFirstBalancedMode,NetworkTimeServiceQuerying",
}

OUTSIDE = (("1.1.1.1", 443), ("8.8.8.8", 443), ("2606:4700:4700::1111", 443))
"""Addresses no worker may reach by itself: a page would then have a way past the proxy."""
OUTSIDE_SECONDS = 2.0

CHECK_LIFETIME_SECONDS = 60.0
"""How long the browser started only to see whether Chromium runs here may live."""
GRACEFUL_SHUTDOWN_SECONDS = 2
"""How long the exit may wait for connections still open and answers still on their way."""
INPUT_SECONDS = 1.0
"""How long the next thing a person does waits for the page to take the one before, which a dialog can hold up."""
LONGEST_DIALOG = 2_000
"""How much of a dialog's text a person is shown."""
LONGEST_ANSWER = 10_000
"""How long the text of a prompt may be, both what the page suggests and what the person answers."""
MAX_VIEWER_MESSAGE = 1 << 20
"""The largest message a live view may send, in bytes."""
LONGEST_SECONDS = 7 * 24 * 3600.0
"""The largest time a request may give: past some size a timer cannot hold it."""
ACTION_GRACE_SECONDS = 5.0
"""What an action may take beyond its own timeout, which does not cover a page too busy to give its title."""
SETTLE_SECONDS = 10.0
"""How long the worker may take after an action to look up the names a page went to, and to send it away."""
RELEASE_SECONDS = 30.0
"""How long a session's end may take before the worker exits all the same, browser and all."""

FINISH_SECONDS = 10.0
"""How long a takeover lets the agent's action, and the page after it, finish before it stops them."""
STOP_SECONDS = 2.0
REST_SECONDS = 3.0
"""How long the page has to come to rest once it was stopped."""
HAND_BACK_SECONDS = 5.0
"""The same as :data:`FINISH_SECONDS`, for the page a person gives back."""
EMPTY_SECONDS = 5.0
TAKEOVER_SECONDS = 8.0
"""How long the page has to answer a new connection: a person's, or the agent's when it gets the page back."""
BLANKING_SECONDS = 2.0
BLANK_PAGE = "about:blank"
IDLE_ROUNDS, IDLE_SECONDS = 3, 0.2
"""How often a process that draws the page is asked whether it is free, and how long it gets after each answer."""
CDP_EVALUATE, CDP_TARGET = "Runtime.evaluate", "Target.getTargetInfo"
CDP_STOP_LOADING, CDP_STOP_SCRIPTS = "Page.stopLoading", "Runtime.terminateExecution"

SESSION_ID_PATTERN = r"^[A-Za-z0-9_-]{16,128}$"

ERROR_BAD_REQUEST = "BadRequest"
ERROR_BUSY = "WorkerBusy"
ERROR_NO_ROUTE = "NoSuchRoute"
ERROR_NO_SESSION = "NoSuchSession"
ERROR_NOT_OPENED = "BrowserNotOpened"
ERROR_REFUSED = "AddressRefused"
ERROR_NOT_IN_CONTROL = "AgentNotInControl"
ERROR_TAKEOVER_REFUSED = "TakeoverRefused"

MSG_NO_PROXY = f"{ENV_PROXY} is not set. A worker's browser reaches the web only through a proxy."
MSG_BAD_PROXY = f"{ENV_PROXY} must look like http://host:port, with no user, password or path."
MSG_BAD_TLS = "Cannot use the certificates in {folder} ({reason}). It must hold {names}."
MSG_TLS_USAGE = (
    "{file} must be a certificate for server use only (extended key usage serverAuth). One that also works for a "
    "client would let this worker command the others."
)
MSG_DIRECT = (
    "This container can reach {address} without the proxy, so a page could too. "
    "Put it on an internal network that only the proxy leads out of."
)
MSG_NO_CHROMIUM = (
    "Chromium did not start with its sandbox on, and the worker never turns it off. In Docker, run the container with "
    "the seccomp profile that ships with the worker. Chromium said: {reason}"
)
MSG_READY = "ready on port {port}"
MSG_BUSY = "This worker already has a session."
MSG_NO_SESSION = "This worker has no session with that id."
MSG_NOT_IN_CONTROL = "The agent does not have the page now."
MSG_TAKEOVER_REFUSED = "A part of the page does not answer, so nobody has the page."
MSG_PAGE_GONE = "the page the session drives is no longer open"
MSG_ENDED_OPENING = "the session ended while its browser was starting"
MSG_UNCHECKED = "the worker could not check in time where the page had been, so it closed the session"
MSG_PROXY_REFUSED = "the proxy did not open it: the address is private, does not exist or did not answer"
MSG_STUCK = "the page did not answer within {seconds:g}s"
REFUSALS = {
    MCP_MSG_BROWSER_REFUSED_PRIVATE.format(env_var=ENV_MCP_PRIVATE_URLS): "that is a private or loopback address",
    MCP_MSG_BROWSER_REFUSED_FILE.format(env_var=ENV_MCP_BROWSER_ALLOW_FILE_URLS): "file: URLs are not opened",
}
"""The library's refusals that name a setting this worker does not have, and what is said instead."""
LOG_OPENED = "session opened, for at most %g seconds"
LOG_ENDED = "session ended: %s; %s"
CGROUP = Path("/sys/fs/cgroup")
MSG_USED = "this container used at most {mib:.0f} MiB of memory and {seconds:.1f} s of processor time"
MSG_USED_UNKNOWN = "what it used is not known"
LOG_NOT_AT_REST = "the page could not be checked, so it counts as not at rest: %s\n%s"
LOG_NOT_PASSED = "the page could not be passed to a person: %s\n%s"
LOG_BAD_INPUT = "a live view sent something no person could do, so it was closed"
LOG_VIEW_FAILED = "a live view ended on an error: %s"
LOG_NOT_RELEASED = "the browser did not close cleanly (%s); it ends with this container"
END_CLOSED, END_EXPIRED, END_LOST, END_NOT_OPENED = "closed", "its time ran out", "the page was lost", "not opened"
END_UNCHECKED = "its page could not be checked"
