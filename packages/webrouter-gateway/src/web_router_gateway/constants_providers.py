"""Names and messages of the credential resolver and the router pool. No message holds a secret, or
a name from gateway.yaml or the caller."""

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
BACKEND_LOOKUPS = (
    "get_provider",
    "get_extract_provider",
    "get_research_provider",
    "get_answer_provider",
    "get_live_data_provider",
    "get_browser_provider",
    "get_browse_provider",
)
"""The router methods every call resolves a backend name through, one per method."""

PROXY_VARIABLES = ("https_proxy", "http_proxy", "all_proxy")
BYPASS_VARIABLE = "no_proxy"
"""What the vendors' HTTP clients read; each has an upper-case form, read only when this one is not set."""
CA_FILE_VARIABLE = "SSL_CERT_FILE"
CA_DIR_VARIABLE = "SSL_CERT_DIR"
"""Where those clients read the CAs to trust; a file wins over a directory."""

MSG_UNKNOWN_SET = "the requested credential set is not defined in gateway.yaml"
MSG_UNKNOWN_LANE = "the requested lane is not defined in gateway.yaml"
MSG_UNKNOWN_PROFILE = "the requested routing profile is not defined in gateway.yaml"
MSG_SECRET_MISSING = "a secret of the requested credential set cannot be read; check its env: and file: references"
MSG_UNKNOWN_VENDOR = "a credential of the requested set names a vendor that is neither a backend nor a data API"
MSG_UNKNOWN_VALUE = "a credential of the requested set names a value its vendor does not take; {vendor} takes {known}"
MSG_VENDOR_TWICE = "the requested credential set holds two credentials for one vendor; keep one"
MSG_DECIDERS_OFF = "the routing profile asks a decider over the network, and gateway.yaml sets external_deciders off"
MSG_PROFILE_NO_SECRET = "the routing profile's decider needs a key; give the profile a secret reference"
MSG_PROFILE_NESTED = "a member of the routing profile's fallback is itself a fallback; list its members instead"
MSG_PROFILE_TWO_KEYED = "the routing profile has two members that take a key; give each its own profile"
MSG_BACKEND_NOT_HELD = "the call names a backend the credential set does not hold, and gateway.yaml sets keyless off"
MSG_POOL_FULL = "all {cap} pooled routers are in use; retry once a call ends"
MSG_POOL_CLOSED = "the router pool is closed; the Gateway is shutting down"
MSG_CLOSE_FAILED = "a retired router failed to close"
MSG_PROXY_INVALID = (
    "{name} is not a proxy URL the Gateway can use; write http://host:port, "
    "and percent-encode special characters in a user name or password"
)
MSG_NO_PROXY_INVALID = "{name} has an entry that is not a host name or an IP address"
MSG_CA_FILE_INVALID = f"{CA_FILE_VARIABLE} does not name a readable PEM file of CA certificates"
MSG_CA_DIR_INVALID = f"{CA_DIR_VARIABLE} does not name an existing directory"
