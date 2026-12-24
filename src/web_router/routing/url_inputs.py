"""The URLs among a call's free-form inputs, such as a live data run's: one rule for the library and the Gateway.

Every string counts, keys included, at any depth, and each word of it on its own, so a URL in free text is found
too. A word is a URL when, with what surrounds a URL in prose stripped and the tabs and line breaks a parser drops
removed, it holds ``://`` with more after it, starts with two slashes or backslashes and goes on, or starts with a
scheme a fetcher or a browser follows, such as ``ftp:`` or ``javascript:``. An id, a slug, ``isbn:123``, a drive
path, a bare ``http`` or ``http://`` is not one.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

from web_router.constants import MCP_BROWSER_REFUSED_SCHEMES
from web_router.constants_urls import (
    INPUT_URL_IGNORED,
    INPUT_URL_SCHEMES,
    INPUT_URL_SLASHES,
    INPUT_URL_TRIMMED,
    URL_BRACKETS,
)

_WORD = re.compile(r"\S+")
_SCHEME = re.compile(r"([a-z][a-z0-9+.-]+):")
"""A URL's scheme, at the start of a word: two characters or more, since one is a drive letter (``C:\\``)."""
_FOLLOWED = INPUT_URL_SCHEMES | MCP_BROWSER_REFUSED_SCHEMES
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
    """Every word of ``text`` that is a URL, stripped of what surrounds it; and, when its host part runs on past the
    word to an ``@``, the URL a fetcher reads there: ``see http://example.com @10.0.0.1/`` names host 10.0.0.1. A
    host part ends at the next ``/``, ``?`` or ``#``, and its host follows the last ``@`` in it."""
    text = text.translate(INPUT_URL_IGNORED)
    urls: list[str] = []
    for token in _WORD.finditer(text):
        word = _bare(token.group())
        if not _is_url(word):
            continue
        urls.append(word)
        start = token.start() + token.group().find(word)
        slashes = word.find("//")
        if slashes < 0:
            continue
        run = text[start : _host_end(text, start + slashes + 2)]
        if "@" in run[len(word) :]:
            urls.append(_bare(word[: slashes + 2] + run[run.rindex("@") + 1 :]))
    return urls


def _host_end(text: str, start: int) -> int:
    """Where the host part that starts at ``start`` ends: its first ``/``, ``?`` or ``#``, or the end of ``text``.

    The next URL in ``text`` holds a slash, so the scans of all its URLs together read it about once.
    """
    end = text.find("/", start)
    end = len(text) if end < 0 else end
    return min([end, *(mark for mark in (text.find("?", start, end), text.find("#", start, end)) if mark >= 0)])


def _bare(word: str) -> str:
    """``word`` without what surrounds a URL in prose: a closing bracket only when it is unmatched.

    One pass from the end, so a word of a thousand brackets costs a thousand steps.
    """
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
    if -1 < word.find("://") < len(word) - 3 or (len(word) > 2 and not word[:2].strip(INPUT_URL_SLASHES)):
        return True
    scheme = _SCHEME.match(word.lower())  # never at a word's end: a trailing colon is stripped as punctuation
    return scheme is not None and scheme.group(1) in _FOLLOWED and bool(word[scheme.end() :].strip(INPUT_URL_SLASHES))
