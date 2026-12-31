"""A long page without the addresses of its links and images, so what fits in a result is the page's words.

A page read as markdown spells out every link and image address. An agent seldom needs one, yet on a navigation-heavy
page they are most of what it is sent, and it pages through the rest to reach the text.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable

from web_router.types import ExtractResponse

_NESTED = r"\((?:[^()\s]|\([^()\s]{0,1000}\)){0,1000}\)"
_ADDRESS = rf"(?:https?:|/|\.{{1,2}}/|#|mailto:|tel:|javascript:|data:)(?:[^()\s]|{_NESTED}){{0,4000}}"
_TITLE = r"(?:\"([^\"]{0,1000})\"|'([^'\n]{0,1000})')"
_TARGET = rf"\(<?{_ADDRESS}>?(?:\s+{_TITLE})?\s*\)"
_IMAGE = re.compile(rf"(?<!\\)!\[((?:\\?[^\]\\\n]|\\[\]\\]){{0,1000}})\]{_TARGET}", re.MULTILINE)
_LINK = re.compile(  # a reader may break a link's words over lines
    rf"(?<!\\)\[((?:\\?[^\[\]\\]|\\[\[\]\\]|\[[^\[\]\n]{{0,200}}\]){{0,1000}})\]{_TARGET}", re.MULTILINE
)
_WORD = re.compile(r"[^\W_]+")
_FENCE = re.compile(r"[ \t]*(`{3,}|~{3,})[^`~\r\n]*")
_MARK = "\0WR_CODE_{}_\0"


def _words(found: re.Match[str]) -> str:
    """The words of a link or image, then its title's when that says more, kept apart from the text beside it.
    A code sample is left whole."""
    text, start, end = found.string, found.start(), found.end()
    title = (found[2] or found[3] or "").strip()
    says_more = Counter(_WORD.findall(title.casefold())) - Counter(_WORD.findall(found[1].casefold()))
    before = " " if start and text[start - 1].isalnum() else ""
    after = " " if text[end : end + 1].isalnum() or text.startswith(("[", "!["), end) else ""
    return f"{before}{found[1].strip()}{f' ({title})' if says_more else ''}{after}"


def _fenced(text: str) -> Iterable[tuple[int, int]]:
    """Ranges of fenced code blocks, line-scanned so an unclosed opener is linear time."""
    lines = text.splitlines(keepends=True)
    starts: list[int] = []
    offset = 0
    for line in lines:
        starts.append(offset)
        offset += len(line)
    at = 0
    while at < len(lines):
        line_start = starts[at]
        if (lines[at].endswith(("\n", "\r"))) and (match := _FENCE.fullmatch(lines[at].rstrip("\r\n"))):
            fence = match.group(1)
            end = at + 1
            while end < len(lines) and not re.fullmatch(rf"[ \t]*{re.escape(fence)}[`~]*[ \t]*(?:\r?\n)?", lines[end]):
                end += 1
            block_end = starts[end] + len(lines[end]) if end < len(lines) else len(text)
            yield line_start, block_end
            at = end + 1
        else:
            at += 1


def _inline(text: str) -> Iterable[tuple[int, int]]:
    """Ranges of inline backtick code spans outside fences."""
    i = 0
    while i < len(text):
        if text[i] != "`" or (i and text[i - 1] == "`"):
            i += 1
            continue
        n = 1
        while i + n < len(text) and text[i + n] == "`":
            n += 1
        close = text.find("`" * n, i + n)
        if close < 0:
            i += n
        else:
            yield i, close + n
            i = close + n


def _without_code(text: str) -> tuple[str, list[str]]:
    """``text`` with code ranges replaced by markers the link regexes cannot match."""
    ranges = sorted([*_fenced(text), *_inline(text)])
    kept: list[str] = []
    out: list[str] = []
    at = 0
    for start, end in ranges:
        if start < at:
            continue
        out.append(text[at:start])
        kept.append(text[start:end])
        out.append(_MARK.format(len(kept) - 1))
        at = end
    out.append(text[at:])
    return "".join(out), kept


def _with_code(text: str, kept: list[str]) -> str:
    """Restore code ranges masked by :func:`_without_code`."""
    for n, code in enumerate(kept):
        text = text.replace(_MARK.format(n), code)
    return text


def without_addresses(text: str) -> str:
    """``text`` with each link and image cut to its words.

    Only a target that looks like an address is taken for a link, so code such as ``handlers[name](event)`` stays.
    So does a link that a code sample or a backslash shows as text.
    """
    plain, code = _without_code(text)
    return _with_code(_LINK.sub(_words, _IMAGE.sub(_words, plain)), code)


def pages_without_addresses(response: ExtractResponse) -> ExtractResponse:
    """``response`` with each page's text :func:`without_addresses`, but one read as HTML, whose markup was asked for,
    or as plain text, which has no markup to cut."""
    documents = [
        document
        if document.format in ("html", "text")
        else document.model_copy(update={"content": without_addresses(document.content)})
        for document in response.documents
    ]
    return response.model_copy(update={"documents": documents})
