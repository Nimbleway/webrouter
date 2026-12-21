"""A governance policy's messages: why a list entry or a policy file is refused when it is built.

Kept apart from :mod:`web_router.constants`, so that file stops growing.
"""

from __future__ import annotations

WILDCARD = "*."
"""A leading ``*.`` on a domain entry: the same entry as without it, since every entry covers its subdomains."""

HOST_PUNCTUATION = frozenset("/:?#@\\%")
"""Characters a hostname never holds: one marks a URL, a path, a port or an escape (``%2e``), not a domain."""

MSG_EMPTY_ALLOW = "an allow list cannot be empty: leave it out (None) to allow everything"
MSG_EMPTY_ENTRY = "an entry cannot be empty"
MSG_HOST_IP = "{entry!r} is an IP address: list hostnames, and screen addresses with url_policy"
MSG_HOST_PATH = "{entry!r} is not a bare hostname: list domains only, with no scheme, path or port"
MSG_HOST_SUFFIX = "{entry!r} is a bare suffix: list a registered domain such as 'example.com'"
MSG_HOST_INVALID = "{entry!r} is not a valid hostname"
MSG_DUPLICATE_VENDOR = "data_apis lists {vendor!r} more than once: give each vendor one rule"
MSG_DUPLICATE_KEY = "the policy file repeats the key {key!r}"
