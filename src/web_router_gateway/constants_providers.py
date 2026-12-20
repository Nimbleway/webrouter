"""Names and messages of the credential resolver and the router pool. No message ever holds a secret."""

from __future__ import annotations

POOL_CAP = 64
"""Routers the pool holds at most, leased or idle; an idle one is closed to make room for a new one."""

PROFILE_AUTO = "auto"
"""The routing profile a call gets when it names none: the library's own ``auto`` order."""

URL_POLICY = "public_only"
"""Every pooled router refuses private and loopback hosts in the URLs it sends."""

KEYLESS_METHODS = ("search", "extract")
"""The ``auto`` chains with a keyless tier; the others hold only backends with a credential."""

BROWSER_METHOD = "browser"
"""The ``auto`` chain whose keyless member is the local browser, which the Gateway never runs."""

MSG_UNKNOWN_SET = "credential set {set!r} is not defined in gateway.yaml"
MSG_UNKNOWN_LANE = "lane {lane!r} is not defined in gateway.yaml"
MSG_UNKNOWN_PROFILE = "routing profile {profile!r} is not defined in gateway.yaml"
MSG_SECRET_MISSING = "credential {credential!r} ({vendor}.{name}): {reason}"
MSG_UNKNOWN_VENDOR = "credential {credential!r} names vendor {vendor!r}, which is neither a backend nor a data API"
MSG_UNKNOWN_VALUE = "credential {credential!r}: {vendor} takes no credential named {name!r}; it takes {known}"
MSG_VENDOR_TWICE = "credential set {set!r} holds two credentials for {vendor} ({first}, {second}); keep one"
MSG_ROUTER_UNSUPPORTED = "routing profile {profile!r} uses router {router!r}; this release routes with auto only"
MSG_PREFERENCE_UNSUPPORTED = "a routing preference ({preference!r}) is not supported in this release"
MSG_POOL_FULL = "all {cap} pooled routers are in use; retry once a call ends"
MSG_POOL_CLOSED = "the router pool is closed; the Gateway is shutting down"
MSG_CLOSE_FAILED = "a retired router failed to close"
