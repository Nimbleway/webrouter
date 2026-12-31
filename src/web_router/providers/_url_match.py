"""Which requested URL a backend's page or failure answers, by one rule for every extract path.

A backend may hand a URL back rewritten (case, a trailing slash, a fragment
dropped) or answer under where a redirect landed. The error-page screen names
a failure by the URL it was asked for, and ``auto`` retries and merges by it,
so both read the URL through the same functions here. Whether a page landed on
another site (:func:`off_site`) is told here too.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from urllib.parse import quote, urldefrag, urlsplit, urlunsplit

from web_router._hostnames import browser_name
from web_router.constants_extract import EXTRACT_COUNTRY_SECOND_LEVELS, EXTRACT_SHORTENER_HOSTS

_ASCII_SAFE = "".join(chr(code) for code in range(0x21, 0x7F))
"""Every printable ASCII character: :func:`_encoded` percent-encodes only what lies outside it, and keeps ``%``."""


def bare_url(url: str) -> str:
    """``url`` as a backend may echo what it fetched: scheme and host lower-cased, no fragment, no trailing slash.

    It is also read in the encoded form a fetcher sends: a non-ASCII host as IDNA (``xn--``), and non-ASCII
    characters in the path and query percent-encoded, every escape in upper case, so ``/café`` is ``/caf%C3%A9``.
    """
    parts = urlsplit(urldefrag(url).url)
    netloc = _idna(parts.netloc.lower())
    return urlunsplit((parts.scheme.lower(), netloc, _encoded(parts.path.rstrip("/")), _encoded(parts.query), ""))


def _idna(netloc: str) -> str:
    """``netloc`` with a non-ASCII host as the ASCII a browser sends, or unchanged where IDNA cannot encode it."""
    if netloc.isascii():
        return netloc
    userinfo, at, hostport = netloc.rpartition("@")
    host, colon, port = hostport.partition(":")
    ascii_host = browser_name(host)
    return netloc if ascii_host is None else f"{userinfo}{at}{ascii_host}{colon}{port}"


def _encoded(text: str) -> str:
    """``text`` with its non-ASCII characters percent-encoded as UTF-8 and every escape upper-cased."""
    return re.sub(r"%[0-9a-fA-F]{2}", lambda escape: escape.group(0).upper(), quote(text, safe=_ASCII_SAFE))


def _by_bare(urls: Iterable[str]) -> dict[str, set[str]]:
    """``urls`` grouped by the form :func:`bare_url` gives them, read once instead of once per answer."""
    index: dict[str, set[str]] = {}
    for url in urls:
        index.setdefault(bare_url(url), set()).add(url)
    return index


def _matcher(urls: Sequence[str]) -> Callable[[str], set[str]]:
    """The rule :func:`asked_for` applies, with the groups built on the first answer that is not an exact hit."""
    known = set(urls)
    index: dict[str, set[str]] | None = None

    def match(url: str) -> set[str]:
        nonlocal index
        if url in known:
            return {url}
        if index is None:
            index = _by_bare(urls)
        found = index.get(bare_url(url))
        # A rewrite that could be either of two URLs asked for proves neither was read.
        return found if found and len(found) == 1 else set()

    return match


def asked_for(url: str, urls: Sequence[str]) -> set[str]:
    """The requested URLs ``url`` stands for: itself when asked for exactly, else the one a backend rewrote into it."""
    return _matcher(urls)(url)


def owners(answered: Sequence[str], urls: Sequence[str], also_claimed: Iterable[str] = ()) -> list[str | None]:
    """The requested URL each of ``answered`` is for, or ``None`` where it cannot be told.

    A URL is matched as :func:`asked_for` reads it, and when exactly one
    answer matches nothing and exactly one requested URL is unclaimed -- by
    the answers or by ``also_claimed``, the URLs the backend reported failed --
    that redirect is the unclaimed URL's. So one requested URL owns its own
    page, or the one redirect it led to, never a second unrelated page.
    """
    match = _matcher(urls)
    matched = [next(iter(match(url)), None) for url in answered]
    claimed = {owner for url in [*answered, *also_claimed] if (owner := next(iter(match(url)), None))}
    unclaimed = [url for url in urls if url not in claimed]
    if matched.count(None) == 1 and len(unclaimed) == 1:
        matched[matched.index(None)] = unclaimed[0]
    return matched


def off_site(asked: str, landed: str) -> bool:
    """Whether ``landed`` is on another site than ``asked``: ``shop.com`` to ``shop.de`` is not, an ad host is."""
    shortener = (urlsplit(asked).hostname or "").removeprefix("www.") in EXTRACT_SHORTENER_HOSTS
    return not shortener and "" not in (_site(asked), _site(landed)) and _site(asked) != _site(landed)


def _site(url: str) -> str:  # The name a host is registered under: `example` for www.example.com, shop.example.co.uk
    labels = (urlsplit(url).hostname or "").removeprefix("www.").split(".")
    country_suffix = len(labels) > 2 and len(labels[-1]) == 2 and labels[-2] in EXTRACT_COUNTRY_SECOND_LEVELS
    return labels[-3 if country_suffix else -2] if len(labels) > 1 else labels[0]
