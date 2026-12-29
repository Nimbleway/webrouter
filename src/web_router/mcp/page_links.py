"""A long page without the addresses of its links and images, so what fits in a result is the page's words.

A page read as markdown spells out every link and image address. An agent seldom needs one, yet on a navigation-heavy
page they are most of what it is sent, and it pages through the rest to reach the text.
"""

from __future__ import annotations

import re
from collections import Counter

from web_router.types import ExtractResponse

_NESTED = r"\((?:[^()\s]|\([^()\s]{0,1000}\)){0,1000}\)"
_ADDRESS = rf"(?:https?:|/|\.{{1,2}}/|#|mailto:|tel:|javascript:|data:)(?:[^()\s]|{_NESTED}){{0,4000}}"
_TITLE = r"(?:\"([^\"]{0,1000})\"|'([^'\n]{0,1000})')"
_TARGET = rf"\(<?{_ADDRESS}>?(?:\s+{_TITLE})?\s*\)"
_CODE = (
    r"^[ \t]*(?P<fence>`{3,}|~{3,})[^\n]*\n(?s:.*?)(?:^[ \t]*(?P=fence)[`~]*[ \t]*$|\Z)"
    r"|(?<!`)(?P<ticks>`+)(?!`)(?s:.{1,1000}?)(?<!`)(?P=ticks)(?!`)"
)
_IMAGE = re.compile(rf"(?<!\\)!\[((?:\\?[^\]\\\n]|\\[\]\\]){{0,1000}})\]{_TARGET}|{_CODE}", re.MULTILINE)
_LINK = re.compile(  # a reader may break a link's words over lines
    rf"(?<!\\)\[((?:\\?[^\[\]\\]|\\[\[\]\\]|\[[^\[\]\n]{{0,200}}\]){{0,1000}})\]{_TARGET}|{_CODE}", re.MULTILINE
)
_WORD = re.compile(r"[^\W_]+")


def _words(found: re.Match[str]) -> str:
    """The words of a link or image, then its title's when that says more, kept apart from the text beside it.
    A code sample is left whole."""
    if found["fence"] or found["ticks"]:
        return found[0]
    text, start, end = found.string, found.start(), found.end()
    title = (found[2] or found[3] or "").strip()
    says_more = Counter(_WORD.findall(title.casefold())) - Counter(_WORD.findall(found[1].casefold()))
    before = " " if start and text[start - 1].isalnum() else ""
    after = " " if text[end : end + 1].isalnum() or text.startswith(("[", "!["), end) else ""
    return f"{before}{found[1].strip()}{f' ({title})' if says_more else ''}{after}"


def without_addresses(text: str) -> str:
    """``text`` with each link and image cut to its words.

    Only a target that looks like an address is taken for a link, so code such as ``handlers[name](event)`` stays.
    So does a link that a code sample or a backslash shows as text.
    """
    return _LINK.sub(_words, _IMAGE.sub(_words, text))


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
