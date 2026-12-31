"""Constants for finding URLs in prose and judging their hosts. Kept apart so ``constants.py`` stops growing."""

import ipaddress

URL_TRAILING_PUNCTUATION = ".,;:!?*"
"""Stripped from a URL found in prose: the end of a sentence, or markdown emphasis (``**url**``), not the address."""

URL_PROSE_STOPS = (
    "\u201c\u201d\u2018\u2019\u201e\u201a\u00ab\u00bb\u2039\u203a"  # typographic quotes and guillemets
    "\u3001\u3002\uff0c\uff1b\uff1a\uff01\uff1f"  # CJK and full-width comma, full stop, ;  :  !  ?
    "\u300c\u300d\u300e\u300f\u3010\u3011\uff08\uff09\u300a\u300b\u3008\u3009"  # CJK and full-width brackets
)
"""Characters that end a URL found in prose, as an ASCII quote does: typographic quotes, which autocorrect writes
in place of ``"`` and ``'``, and full-width CJK punctuation, which follows a URL with no space between them.
Listed rather than every Unicode punctuation mark, so a path such as ``/wiki/Mason\N{EN DASH}Dixon_line`` keeps
its dash."""

URL_BRACKETS = {")": "(", "]": "[", "}": "{"}
"""Each closing bracket and its opener: a URL found in prose keeps a closing bracket only when it opened it."""

METADATA_HOSTS: frozenset[str] = frozenset(
    {
        "169.254.169.254",
        "fd00:ec2::254",
        "169.254.170.2",
        "100.100.100.200",
        "metadata",
        "metadata.google.internal",
        "metadata.goog",
        "instance-data",
        "instance-data.ec2.internal",
    }
)
"""Cloud metadata endpoints, which hand out the machine's own credentials to whoever asks from inside it."""

LOOPBACK_NAMES: frozenset[str] = frozenset({"localhost", "0.0.0.0"})
"""Hostnames treated as the loopback interface, beside every 127/8 and ``::1`` address."""

LEGACY_IPV4_PATTERN = r"(?:0x[0-9a-f]*|[0-9]+)(?:\.(?:0x[0-9a-f]*|[0-9]+)){0,3}"
"""The decimal, hex, octal and short IPv4 spellings a browser accepts, as a lowercased host (a bare ``0x`` is 0).

Only a host of this shape is handed to ``inet_aton``, which would otherwise be
asked to read names it has no business reading.
"""

URL_SCHEMES: frozenset[str] = frozenset({"http", "https"})
"""The schemes a routed call's URLs may use, with any ``url_policy`` or none."""

LOCALHOST_SUFFIX = ".localhost"
"""Every name under ``localhost`` is loopback (RFC 6761)."""

URL_REFUSED_KEY = "url:{host}"
"""How the decision record's ``dropped`` names a URL the policy refused: by scheme and host, never in full."""

MSG_URL_POLICY = "url_policy takes {known} or None; got {got!r}."
MSG_URL_SCHEME = "the scheme {scheme!r} is not http or https"
MSG_URL_UNPARSEABLE = "the URL cannot be parsed"
MSG_URL_NO_HOST = "the URL has no host"
MSG_URL_LOOPBACK = "the host is loopback"
MSG_URL_METADATA = "the host is a cloud metadata endpoint"
MSG_URL_PRIVATE = "the host is a private, shared or reserved address"
MSG_URL_AMBIGUOUS = "a browser could read the host differently from how it is checked"
MSG_URL_UNRESOLVED = "the host name does not resolve here"
PINNED_HOST_HEADER = "Host"
"""The header a pinned request keeps its name in, once its URL names the checked address."""
PINNED_TLS_NAME = "sni_hostname"
"""The httpcore request extension a pinned request keeps its name in, for TLS to verify the certificate against."""
PINNED_CLOSE = {"Connection": "close"}
"""Sent with every pinned request, so its connection, checked for one name, never goes back to the pool."""

AUTHORITY_REFUSED = "\\@%"
"""Characters ``public_only`` refuses in a URL's authority: a browser ends the host at a backslash, ``@`` brings
userinfo, and a browser decodes a ``%``-encoded host, so each can make it connect somewhere other than checked."""

BEFORE_AUTHORITY = "/\t\r\n"
"""What may stand between a URL's scheme and its host: slashes, and the characters a browser drops from any URL."""

MSG_PLAN_EXTRACT_NO_URL = "plan() has extract to run but found no http(s) URL in the prompt: write the URL into it."
MSG_PLAN_EXTRACT_REFUSED = "plan() has extract to run but found only URLs url_policy refuses ({refused})."

NAT64_PREFIX = ipaddress.IPv6Network("64:ff9b::/96")
"""The well-known NAT64 prefix (RFC 6052): an address in it reaches the IPv4 address in its low 32 bits."""

IPV4_COMPATIBLE_PREFIX = ipaddress.IPv6Network("::/96")
"""The deprecated IPv4-compatible form (RFC 4291): ``::a.b.c.d`` is read as the IPv4 address it carries."""

INPUT_URL_SCHEMES: frozenset[str] = frozenset({"http", "https", "ftp", "file", "ws", "wss", "gopher"})
"""Schemes a fetcher can follow: a word that starts with one of them and goes on is a URL, wherever it is."""

URL_PARSER_TRIMMED = "".join(map(chr, range(0x21)))
"""What a URL parser trims from a URL's ends: control characters and space."""

INPUT_URL_TRIMMED = URL_PARSER_TRIMMED + "\"'<>([{" + URL_TRAILING_PUNCTUATION + URL_PROSE_STOPS
"""What is stripped from a word's ends before it is read: what a URL parser trims (control characters and space),
and the quotes (typographic ones too), openers and punctuation around a URL in prose. A closing bracket goes only
when the word holds more of it than of its opener (``URL_BRACKETS``), so ``javascript:alert(1)`` keeps its last one."""

INPUT_URL_IGNORED = dict.fromkeys(map(ord, "\t\n\r"))
"""What a URL parser drops anywhere in a URL, and so is dropped first."""

INPUT_URL_SLASHES = "/\\"
"""A word that starts with two of these, in any mix, is a scheme-relative URL: parsers read either as a slash."""


MCP_MSG_URL_VALUES_MOVED = (
    "web_router.mcp.urls.url_values is deprecated and will be removed: use web_router.routing.url_inputs.input_urls."
)
