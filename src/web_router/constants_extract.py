"""Extract's constants: what it reads as a page that is not the page asked for, and the MCP extract tool's schema.

Kept apart from :mod:`web_router.constants`, so that file stops growing; it
imports the extract tool's tables from here.
"""

from __future__ import annotations

import re
from typing import Any, Final, get_args

from web_router.constants_search import MCP_MAX_AGE_PROPERTY, described
from web_router.types import ExtractFormat, ExtractRequest

MSG_EXTRACT_CHALLENGE: Final = "the backend got a bot challenge instead of the page"
"""A Cloudflare "Just a moment..." page, a CAPTCHA, a "verify you are human" check."""

MSG_EXTRACT_LOGIN_WALL: Final = "the backend got a sign-in page instead of the page"
"""A login wall: the page shows its content only to a signed-in visitor."""

MSG_EXTRACT_RETRY_BLANK: Final = "[{provider}] returned a blank page"
"""Why a URL ``auto`` retried stays failed when the later member read it as a page with no text."""

MSG_EXTRACT_FETCHED_NOTHING: Final = "the backend fetched nothing and reported status {status!r}"
"""A backend's own fetch state saying it got no page, as Nimble's ``status`` does: no page came back."""

MSG_EXTRACT_NEAR_EMPTY: Final = (
    "the page has almost no text: it may be a shell its scripts fill in, or a placeholder rather than the page"
)
"""The warning on a document with under :data:`EXTRACT_NEAR_EMPTY_CHARS` characters of text."""

EXTRACT_CONTENT_TYPE_HEADER: Final = "content-type"
"""The response header that names a body's media type, on a backend that answers with the page itself."""

EXTRACT_HTML_CONTENT_TYPES: Final = frozenset({"text/html", "application/xhtml+xml"})
"""Media types that are a page's HTML, so a body served as one may be labelled ``html``.

:func:`~web_router.providers._utils.is_html` compares the type alone, in lower case: its case and the parameters after
it, such as ``; charset=utf-8``, carry no meaning here, and a longer type that only starts like one is another type.
"""

EXTRACT_NEAR_EMPTY_CHARS: Final = 64
"""Below this many characters of text a page is near-empty: it carries a warning.

A script-rendered shell comes back as a few dozen characters. Some real
answers are that short too -- a plain-text endpoint, a one-line JSON reply --
which is why such a page stays a document rather than a failure, and ``auto``
does not try another backend for it.
"""

MSG_EXTRACT_TRACKER_PIXEL: Final = "the backend got a tracking pixel instead of the page"
"""The warning on a page that is a 1x1 image or a tracking pixel; ``auto`` tries the next backend for its URL."""

MSG_EXTRACT_OFF_SITE: Final = "the backend landed on another site than the one asked for"
"""The warning on a page a redirect took to another site; ``auto`` tries the next backend for its URL."""

MSG_EXTRACT_RAW_PDF: Final = "the backend returned the PDF file's raw bytes, not its text"
"""The warning on a page whose body is a PDF file as it came; ``auto`` tries the next backend for its URL."""
EXTRACT_NOT_THE_PAGE: Final = frozenset({MSG_EXTRACT_TRACKER_PIXEL, MSG_EXTRACT_RAW_PDF})
"""The warnings of a page that is not the one asked for: ``auto`` fails its URL on to the next member even when none
is left."""
EXTRACT_FAILED_OVER: Final = EXTRACT_NOT_THE_PAGE | {MSG_EXTRACT_OFF_SITE}
"""The warnings of a page ``auto`` tries another backend for: a cache never keeps it. A near-empty page is not among
them, since some real answers are that short."""

_PDF_SCALAR: Final = r"(?:[-+]?(?:\d+(?:\.\d*)?|\.\d+)|true|false|null|/[^\s/<>\[\]()%]+|\d+\s+\d+\s+R)"
"""A PDF object's body when it is a single value: a number, a boolean, null, a name or a reference (``5 0 R``)."""

_PDF_OBJECT: Final = r"\d+\s+\d+\s+obj\b"
"""An object header, ``1 0 obj``."""

_PDF_ON_ONE_LINE: Final = rf"[^\S\r\n](?:[^\S\r\n]|%[^%\r\n]*?(?=%|[^\S\r\n]+{_PDF_OBJECT}))*+"
"""A body whose newlines were collapsed: on the header's line, spaces and comments that each run to the next ``%``
or to the object header (``%PDF-1.4 %âã %Made by a tool 1 0 obj <<``)."""

_PDF_OVER_LINES: Final = r"\s(?:\s|%[^\r\n]*+[\r\n])*+"
"""A body with its newlines: whitespace and comments that each run to the end of their line (``%âãÏÓ``)."""

EXTRACT_RAW_PDF: Final = re.compile(
    rf"\A\s*%PDF-\d\.\d(?=\s.{{0,1024}}?{_PDF_OBJECT})(?:{_PDF_ON_ONE_LINE}|{_PDF_OVER_LINES}){_PDF_OBJECT}"
    rf"\s*(?:<<|<>\s+stream(?!\S)|<>stream[\r\n]|\[|{_PDF_SCALAR}\s*endobj\b)",
    re.DOTALL,
)
"""How a PDF file's body begins: its version header, then only whitespace and comments up to an object
(``1 0 obj``) within the next kilobyte, whose body opens a dictionary or an array, or is one value closed by
``endobj`` (``1 0 obj 612 endobj``).

Neither the header nor ``1 0 obj`` is enough on its own: a guide to the format can open with ``%PDF-1.7`` and
quote an object header in its prose or in a comment line, and either keeps it a page. A backend that collapsed the
file's whitespace (``%PDF-1.4 %âã 1 0 obj <<``) still matches. Markdown can also reduce a stream dictionary to
``<>``. Require the following ``stream`` keyword in that case since ``<>`` alone is an empty hex string. Written
as ``<>stream`` it must end its line, as a file's does, so prose that quotes it stays a page.
Only the first :data:`EXTRACT_RAW_PDF_PREFIX` characters are matched.
"""

EXTRACT_RAW_PDF_PREFIX: Final = 2048
"""How much of a body :data:`EXTRACT_RAW_PDF` reads: the header, the kilobyte after it and a whole first object.

The body is a backend's untrusted text. Matching a fixed prefix keeps the check's cost the same whatever the page's
length, such as a long run of digits that never reaches ``endobj``.
"""

MSG_EXTRACT_JUNK: Final = "[{provider}] {reason}"
"""Why ``auto`` failed a junk page's URL on to the next backend: the backend, and the page's warning."""

EXTRACT_COUNTRY_SECOND_LEVELS: Final = frozenset({"ac", "co", "com", "edu", "go", "gov", "ne", "net", "or", "org"})
"""Labels before a country code that make a suffix (``co.uk``, ``com.au``): ``bar.co`` is a site, ``co.uk`` is not."""

EXTRACT_PIXEL_MAX_CHARS: Final = 200
"""A tracking pixel's text is shorter than this: a longer page that mentions one is an article about it."""

EXTRACT_PIXEL_TEXT: Final = re.compile(
    r"\b1\s*[x\u00d7]\s*1(?:\s*px)?\s+(?:transparent\s+)?(?:image|pixel|gif|png)\b"
    r"|\b(?:tracking|tracker|transparent|spacer)\s+(?:pixel|gif|image)\b",
    re.IGNORECASE,
)
"""What a tracking pixel's title or text says: ``A 1x1 image``, ``tracking pixel``, ``transparent gif``."""

EXTRACT_SHORTENER_HOSTS: Final = frozenset(
    {"t.co", "bit.ly", "goo.gl", "tinyurl.com", "ow.ly", "lnkd.in", "buff.ly", "is.gd", "cutt.ly", "rebrand.ly"}
)
"""Link shorteners: landing on another site is what a link from one is for, so it is never read as off-site."""

EXTRACT_WALL_MAX_CHARS: Final = 3000
"""Text markers count only on a page whose text, an HTML body's without its tags, scripts, styles, inert
templates and comments, is shorter than this; an article that mentions a challenge page is not one."""

EXTRACT_CHALLENGE_TITLE: Final = re.compile(
    r"^\s*(?:just a moment|attention required|access denied|security check|are you a robot|"
    r"verify(?:ing)? you are (?:a )?human|one more step|pardon our interruption|captcha)\b"
    r"[\s.\u2026!?]*(?:$|[|\-\u2013\u2014:\u00b7])",
    re.IGNORECASE,
)
"""A challenge page's title, alone or before a separator: ``Just a moment...``, ``Attention Required! | Cloudflare``."""

EXTRACT_LOGIN_TITLE: Final = re.compile(
    r"^\s*(?:\w+\s+)?(?:sign in|sign-in|signin|log in|log-in|login|sign up)\b"
    r"[\s.\u2026!?]*(?:$|[|\-\u2013\u2014:\u00b7,])",
    re.IGNORECASE,
)
"""A sign-in page's title, alone or before a separator, after at most one word.

``Sign In | LinkedIn``, ``LinkedIn Login, Sign in``, ``Login - Example`` match.

``Sign in with Apple: a guide`` does not match: a word follows the phrase, not a separator.
"""

EXTRACT_CHALLENGE_MARKERS: Final = (
    "checking your browser before accessing",
    "enable javascript and cookies to continue",
    "verify you are human",
    "verifying you are human",
    "complete the security check",
    "please solve the captcha",
    "press & hold to confirm you are",
)
"""Phrases of a challenge page's visible text, matched case-blind when shorter than :data:`EXTRACT_WALL_MAX_CHARS`."""

EXTRACT_CHALLENGE_HTML_MARKERS: Final = (
    "cf-browser-verification",
    "cf_chl_",
)
"""Challenge-page tokens that live in HTML markup or inline scripts, matched when visible text is shorter than
:data:`EXTRACT_WALL_MAX_CHARS`."""

EXTRACT_LOGIN_MARKERS: Final = (
    "sign in to continue",
    "sign in to view",
    "log in to continue",
    "login to continue",
    "log in to view",
    "you need to sign in",
    "join to view",
)
"""Phrases of a login wall's text, matched like :data:`EXTRACT_CHALLENGE_MARKERS`.

Only phrases that gate the page itself: "you must be logged in" and "please log in to" end the comment form of
many a short post, so they are not here.
"""

EXTRACT_LOGIN_URL_PARTS: Final = ("/authwall",)
"""How the path a login wall redirects to begins, whatever the page's length: LinkedIn's is ``/authwall``."""

HTML_NON_TEXT: Final = re.compile(r"<(script|style)\b.*?</\1>|<[^>]*>", re.IGNORECASE | re.DOTALL)
"""Unused, and kept because it shipped in 0.19.0: what an HTML body holds besides its text, as a pattern."""

# The SDK accepts raw profile names. MCP browser_open offers only operator-configured aliases.
# MCP extract does not expose saved identities.
MCP_EXTRACT_PROPERTIES: dict[str, dict[str, Any]] = {
    "urls": {
        "type": "array",
        "items": {"type": "string"},
        "minItems": 1,
        "description": described(ExtractRequest, "urls"),
    },
    "format": {
        "type": "string",
        "enum": list(get_args(ExtractFormat)),
        "description": "A backend that cannot produce it refuses rather than return another.",
    },
    "data_apis": {
        "type": "boolean",
        "description": "Also list each page's site's vendor data APIs; free, never run. On by default.",
    },
    "configured_only": {"type": "boolean", "description": "Only data APIs whose credentials are set here."},
    "max_age": MCP_MAX_AGE_PROPERTY,
}

# A tool description is the routing decision: the model choosing between the tools is the actual router
# (`web_run` hands it to ours), and latency and cost are what it chooses on.
MCP_DESC_EXTRACT = (
    "Read pages you have URLs for, as markdown, HTML or text, in a few seconds. It reads, it does not "
    "find: URLs come from `search`, the user or a page. A page behind a login or clicks is "
    "`browser_open`'s. vendor='max' races every backend, one fetch each: only when the user wants speed "
    "over cost. `data_apis`: its site's data APIs, for `call_data_api`."
)
