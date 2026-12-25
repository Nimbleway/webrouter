"""What the browser worker is set to, and what it says."""

from __future__ import annotations

from pathlib import Path

WORKER_PROG = "webrouter-browser-worker"
EXIT_REFUSED = 2

ENV_PROXY = "WEB_ROUTER_BROWSER_PROXY"
PROXY_SCHEME = "http"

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

OUTSIDE = (("1.1.1.1", 443), ("8.8.8.8", 443))
"""Addresses no worker may reach by itself: a page would then have a way past the proxy."""
OUTSIDE_SECONDS = 2.0

CHECK_LIFETIME_SECONDS = 60.0
"""How long the browser started only to see whether Chromium runs here may live."""
GRACEFUL_SHUTDOWN_SECONDS = 10
RELEASE_SECONDS = 30.0
"""How long a session's end may take before the worker exits all the same, browser and all."""

SESSION_ID_PATTERN = r"^[A-Za-z0-9_-]{16,128}$"

ERROR_BAD_REQUEST = "BadRequest"
ERROR_BUSY = "WorkerBusy"
ERROR_NO_SESSION = "NoSuchSession"
ERROR_NOT_OPENED = "BrowserNotOpened"
ERROR_REFUSED = "AddressRefused"

MSG_NO_PROXY = f"{ENV_PROXY} is not set. A worker's browser reaches the web only through a proxy."
MSG_BAD_PROXY = f"{ENV_PROXY} must look like http://host:port, with no user, password or path."
MSG_BAD_TLS = "Cannot use the certificates in {folder} ({reason}). It must hold {names}."
MSG_DIRECT = (
    "This container can reach {address} without the proxy, so a page could too. "
    "Put it on an internal network that only the proxy leads out of."
)
MSG_NO_CHROMIUM = (
    "Chromium did not start with its sandbox on. Run the container with the seccomp profile that ships with the "
    "worker; the worker never turns the sandbox off. Chromium said: {reason}"
)
MSG_READY = "ready on port {port}"
MSG_BUSY = "This worker already has a session."
MSG_NO_SESSION = "This worker has no session with that id."
LOG_OPENED = "session opened, for at most %g seconds"
LOG_ENDED = "session ended: %s"
LOG_NOT_RELEASED = "the browser did not close cleanly (%s); it ends with this container"
END_CLOSED, END_EXPIRED, END_LOST, END_NOT_OPENED = "closed", "its time ran out", "the page was lost", "not opened"
