"""A governance policy's messages: why a list entry or a policy file is refused when it is built.

Kept apart from :mod:`web_router.constants`, so that file stops growing.
"""

from __future__ import annotations

WILDCARD = "*."
"""A leading ``*.`` on a domain entry: the same entry as without it, since every entry covers its subdomains."""

HOST_PUNCTUATION = frozenset("/:?#@\\%")
"""Characters a hostname never holds: one marks a URL, a path, a port or an escape (``%2e``), not a domain."""

# No message names the rejected value: an entry may be a URL carrying a credential.
MSG_EMPTY_ALLOW = "an allow list cannot be empty: leave it out (None) to allow everything"
MSG_EMPTY_ENTRY = "an entry cannot be empty"
MSG_HOST_IP = "the entry is an IP address: list hostnames, and screen addresses with url_policy"
MSG_HOST_PATH = "the entry is not a bare hostname: list domains only, with no scheme, path or port"
MSG_HOST_SUFFIX = "the entry is a bare suffix: list a registered domain such as 'example.com'"
MSG_HOST_INVALID = "the entry is not a valid hostname"
MSG_DUPLICATE_VENDOR = "a vendor is listed more than once: give each vendor one rule"
MSG_DUPLICATE_KEY = "the policy file repeats a key"
MSG_NOT_JSON = "the policy file is not JSON: check that it is UTF-8 text and not nested too deeply"
MSG_NO_COMMON_ENTRY = (
    "the {field} allow lists of {layers} share no entry, so no call could pass: widen one or drop a layer"
)
MAX_HOST_LENGTH = 253
"""The longest name DNS can hold, without its trailing dot: a longer domain entry could match no site."""
MSG_UNKNOWN_FIELD = "unknown field: this rule takes {fields}"
