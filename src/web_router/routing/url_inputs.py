"""The URLs among a call's free-form inputs, such as a live data run's: one rule for the library and the Gateway.

Every string counts, keys included, at any depth. A whole string that, with what a parser trims removed, starts with
a followed scheme (``http:``, ``file:``, ``javascript:``, ...) or two slashes, and holds more, is a URL, as a
fetcher reads it. Each word counts on its own too, and the text is read again with the tabs and line breaks a parser
drops removed. A word is a URL when it holds ``://``, starts with two slashes or backslashes, starts with a scheme
followed by ``/``, or starts with a followed scheme and anything after it. A word with a URL glued to other text
(``url=https://...``, ``[docs](https://...)``) is read from the scheme before its ``://``, with each later address
in it, unless that text could name a host or a scheme itself (``10.0.0.1/x?u=https://...``, not
``"url":"https://...``): then the whole word is checked. A word that starts with a URL is that one URL. An id,
``isbn:123``, a drive path such as ``C:\\x``, or a bare ``http`` or ``http:`` is not one.
"""

from __future__ import annotations

import re
import string
from bisect import bisect_left
from collections.abc import Mapping
from itertools import pairwise

from web_router.constants import MCP_BROWSER_REFUSED_SCHEMES
from web_router.constants_urls import (
    INPUT_URL_IGNORED,
    INPUT_URL_SCHEMES,
    INPUT_URL_SLASHES,
    INPUT_URL_TRIMMED,
    URL_BRACKETS,
    URL_PARSER_TRIMMED,
)

_WORD = re.compile(r"(?<!\S)[^\s:/\\]*[:/\\]\S*")
"""A word that holds a colon, slash or backslash: no other word can be or start a URL. Anchored at a word's start,
so each word is tried once."""
_HOST_ENDS = re.compile(r"[/?#]")
_AT = re.compile("@")
_SPACE = re.compile(r"\s")
_SCHEME = re.compile(r"([a-z][a-z0-9+.-]*):")
"""A URL's scheme, at the start of a word."""
_SCHEME_CHARS = string.ascii_letters + string.digits + "+.-"
_QUOTES = "\"'`"
_ADDRESS_MARKS = frozenset("/\\@.:?#%")
"""Characters of a host, a path or a scheme: text glued before a URL that holds one is read with the URL, never
cut off (``10.0.0.1/x?u=https://``, ``10.0.0.1:\thttps://``)."""
_FOLLOWED = INPUT_URL_SCHEMES | MCP_BROWSER_REFUSED_SCHEMES
_LATER = re.compile(
    rf"(?<![{_SCHEME_CHARS}])(?:[a-zA-Z][{_SCHEME_CHARS}]*:(?=/)"
    rf"|(?i:{'|'.join(map(re.escape, sorted(_FOLLOWED)))}):(?=.))|(?<![:/\\])[/\\]{{2}}"
)
"""An address inside a word: a scheme and a slash, a followed scheme and more, or two slashes after no colon."""
_CLOSERS = {opener: closer for closer, opener in URL_BRACKETS.items()}
"""Each opening bracket's closer: an opener cut from a word's end leaves one more of its closers unmatched."""


class InputsTooLargeError(ValueError):
    """The inputs nest deeper, or hold more values, than the caller allows, so not every URL could be checked."""


def input_urls(inputs: object, *, max_depth: int | None = None, max_values: int | None = None) -> list[str]:
    """Every URL among ``inputs``, in lists and objects (keys too) at any depth, as the module says.

    Raises:
        InputsTooLargeError: ``inputs`` nests deeper than ``max_depth`` or holds more than ``max_values`` values,
            counting keys, objects and lists.
    """
    found: list[str] = []
    pending: list[tuple[object, int]] = [(inputs, 0)]
    for count, (value, depth) in enumerate(pending, start=1):
        if (max_depth is not None and depth > max_depth) or (max_values is not None and count > max_values):
            raise InputsTooLargeError
        if isinstance(value, Mapping):
            pending += [(one, depth + 1) for pair in value.items() for one in pair]
        elif isinstance(value, list):
            pending += [(one, depth + 1) for one in value]
        elif isinstance(value, str):
            found += _text_urls(value)
    return found


def _text_urls(text: str) -> list[str]:
    """Every URL in ``text``, once each: its words as written; again with the tabs and line breaks a parser drops
    removed, where a word with ``://`` counts only when it starts with a followed scheme or two slashes or the text
    before its scheme could name a host, so the word before a line break is not glued onto the URL after it; and the
    whole text when it starts like a URL, holds more, and its first word holds no ``://``, as in ``http: 404``."""
    joined = text.translate(INPUT_URL_IGNORED)
    bare = joined.strip(URL_PARSER_TRIMMED)
    whole = (prefix := _prefix(bare)) is not None and prefix[1] < len(bare) and "://" not in bare.split(maxsplit=1)[0]
    found = _scan(text, glued=False) + (_scan(joined, glued=True) if joined != text else [])
    return list(dict.fromkeys(found + ([bare] if whole else [])))


def _scan(text: str, *, glued: bool) -> list[str]:
    """The URL words of ``text``; and, for a word that starts with a followed scheme or two slashes, even with
    nothing after them, the URL a fetcher reads when its host part runs on past the word to an ``@``
    (``see http://example.com @10.0.0.1/``): the host part ends at the next ``/``, ``?`` or ``#``, and its host
    follows its last ``@``, up to a space. Positions are looked up, never rescanned, so many words cost one pass."""
    ends = [mark.start() for mark in _HOST_ENDS.finditer(text)]
    ats = [mark.start() for mark in _AT.finditer(text)]
    urls: list[str] = []
    named: set[tuple[int, int]] = set()
    for token in _WORD.finditer(text):
        lead = token.group().lstrip(INPUT_URL_TRIMMED)
        cut = _url_start(lead)
        front, lead = cut or lead != token.group(), lead[cut:]  # text glued in front, punctuation included
        prefix, url = _prefix(lead), _is_url(lead)  # a word that is a URL once trimmed is one before
        if prefix is None and not url:
            continue
        start, word = token.end() - len(lead), _bare(lead)
        mark = lead.find("://")
        # glued: the text before the scheme is read with the URL only when it could name a host or a scheme
        if url and (prefix or not glued or mark < 0 or _names_address(lead[: _scheme_start(lead, mark)])):
            urls.append(word if _is_url(word) else lead)
            urls.extend(_later_urls(lead) if front else ())
        if prefix is None:
            continue
        after = bisect_left(ends, start + prefix[1])
        end = ends[after] if after < len(ends) else len(text)
        before = bisect_left(ats, end) - 1
        at = ats[before] if before >= 0 else -1
        if at >= start + len(word) and (at, end) not in named:
            named.add((at, end))
            space = _SPACE.search(text, at + 1, end)
            urls.append(_bare(prefix[0] + text[at + 1 : space.start() if space else end]))
    return urls


def _url_start(word: str) -> int:
    """Where the URL in ``word`` starts: at the scheme before its first ``://`` when other text is glued in front
    (``url=https://...``), as a parser that finds it reads it; 0 when no scheme comes before the ``://``, or when
    the text in front could name a host or a scheme (``ftp:https://``, ``10.0.0.1/x?u=https://``), checked with it."""
    mark = word.find("://")
    if mark <= 0:
        return 0
    start = _scheme_start(word, mark)
    return start if start < mark and not _names_address(word[:start]) else 0


def _later_urls(word: str) -> list[str]:
    """Each address after the first in ``word`` (``_LATER``), up to the start of the next: one pass."""
    starts = [mark.start() for mark in _LATER.finditer(word, 1)]
    return [_bare(word[start:end]) for start, end in pairwise([*starts, len(word)])]


def _scheme_start(word: str, mark: int) -> int:
    """Where the scheme that ends at ``mark`` starts: the first letter of the scheme characters before it."""
    start = mark
    while start and word[start - 1] in _SCHEME_CHARS:
        start -= 1
    while start < mark and word[start] not in string.ascii_letters:
        start += 1
    return start


def _names_address(text: str) -> bool:
    """Whether ``text`` glued before a URL could name a host or a scheme of its own (``_ADDRESS_MARKS``)."""
    text = text.rstrip(_QUOTES)
    name = text[:-1]
    if text.endswith(":") and name[len(name.rstrip(_SCHEME_CHARS)) :].lower() not in _FOLLOWED:
        text = name  # a colon that sets a name apart, as in ``url:https://`` or ``{"url":"https://``
    return bool(_ADDRESS_MARKS.intersection(text))


def _prefix(word: str) -> tuple[str, int] | None:
    """For a word that starts with a followed scheme or two slashes: how a fetcher writes that start (``http://`` or
    ``//``), and where the host part after it begins. ``None`` for any other word."""
    scheme = _SCHEME.match(word.lower())
    if scheme is not None and scheme.group(1) in _FOLLOWED:
        rest = word[scheme.end() :]
        return f"{scheme.group(1)}://", len(word) - len(rest.lstrip(INPUT_URL_SLASHES))
    if len(word) > 1 and not word[:2].strip(INPUT_URL_SLASHES):
        return "//", len(word) - len(word.lstrip(INPUT_URL_SLASHES))
    return None


def _bare(word: str) -> str:
    """``word`` without what surrounds a URL in prose: a closing bracket only when it is unmatched. One pass from
    the end, so a word of a thousand brackets costs a thousand steps."""
    word = word.lstrip(INPUT_URL_TRIMMED)
    unmatched = {closer: word.count(closer) - word.count(opener) for closer, opener in URL_BRACKETS.items()}
    end = len(word)
    while end:
        char = word[end - 1]
        if unmatched.get(char, 0) > 0:
            unmatched[char] -= 1
        elif char in _CLOSERS:
            unmatched[_CLOSERS[char]] += 1
        elif char not in INPUT_URL_TRIMMED:
            break
        end -= 1
    return word[:end]


def _is_url(word: str) -> bool:
    if "://" in word or (len(word) > 1 and not word[:2].strip(INPUT_URL_SLASHES)):
        return True
    scheme = _SCHEME.match(word.lower())
    if scheme is None:
        return False
    rest = word[scheme.end() :]
    return rest.startswith("/") or (scheme.group(1) in _FOLLOWED and bool(rest))
