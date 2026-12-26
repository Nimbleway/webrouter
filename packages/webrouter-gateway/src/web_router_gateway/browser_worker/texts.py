"""The texts a person typed, and how they are replaced in what the agent reads."""

from __future__ import annotations

import functools
import html.entities
import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterator

from web_router.constants_snapshot import BROWSER_HIDDEN_VALUE
from web_router_gateway.browser_worker.constants_typed import (
    LEAST_TYPED_CHARS,
    LEAST_TYPED_DIGITS,
    LONGEST_TYPED_LINE,
    MOST_TYPED_CHARS,
    MOST_TYPED_FIELDS,
)

_QUOTED = {'"': r"\\\"", "'": "&apos;|''", "\\": r"\\\\", "/": r"\\/"}
"""How a string in JSON, JavaScript or YAML writes a character, where it has a way of its own."""

_GROUPED = r"[ \u00a0\u2009-\u2015\u202f().,/+-]"
"""What stands between the digits of a card, a phone number, a date or an amount."""
_BETWEEN = rf"(?:{_GROUPED}|\\/|\\u00a0|&nbsp;|&#160;|&#xa0;|%(?:25)*(?:C2%(?:25)*A0|2[089b-fB-F])){{0,3}}"
"""The same, also as HTML, JSON or an address writes the most common."""
_ESCAPES = (r"%[0-9a-fA-F]{2}", r"%25[0-9a-fA-F]{2}", r"%2525[0-9a-fA-F]{2}", r"\\[nrt]", r"\\u[0-9a-fA-F]{4}")
_BEFORE = "|".join([r"(?<!\w)", *(f"(?<={one})" for one in _ESCAPES)])
"""Where a number may begin: not within a word, though right after a character an address or JSON writes in letters."""


class Texts:
    """Every text a field held, less the steps on the way to it. Kept in this process only."""

    def __init__(self) -> None:
        self._fields: dict[str, list[str]] = {}
        self._shortened = ""
        """The field whose last change was one deletion or more, if that was the last change of all."""

    def note(self, field: str, text: str) -> None:
        """Remember that ``field`` holds ``text`` now."""
        if field not in self._fields and len(self._fields) >= MOST_TYPED_FIELDS:
            del self._fields[next(iter(self._fields))]  # the oldest
        held = self._fields.setdefault(field, [""])
        if text == held[-1]:
            self._shortened = ""  # the person is done with it: what they delete next is another change
            return
        shortened = _adds_to(held[-1], text)
        one_less = shortened and len(held[-1]) - len(text) == 1
        if _adds_to(text, held[-1]) or (one_less and field == self._shortened):
            held[-1] = text  # one more key of the same text, typed or deleted
        else:
            held.append(text)
        self._shortened = field if shortened else ""
        while sum(map(len, self._all())) > MOST_TYPED_CHARS:
            longest = max(self._all(), key=len)
            for texts in self._fields.values():
                texts[:] = [one if one != longest else "" for one in texts]

    def holds(self, text: str) -> bool:
        """Whether a field held exactly ``text``, or the same number in other groups."""
        number = _number(text)
        return bool(text) and any(text == one or (number and number == _number(one)) for one in self._all())

    def hide(self, text: str) -> str:
        """``text`` without what a person typed, also as an address or HTML writes it."""
        pieces, numbers = _sought(tuple(self._all()))
        text = _pattern(pieces).sub(BROWSER_HIDDEN_VALUE, text) if pieces else text
        return _numbers(numbers).sub(BROWSER_HIDDEN_VALUE, text) if numbers else text

    def _all(self) -> Iterator[str]:
        return (text for texts in self._fields.values() for text in texts)


@functools.lru_cache(maxsize=1)
def _sought(typed: tuple[str, ...]) -> tuple[frozenset[str], frozenset[str]]:
    """The pieces and the numbers to look for, worked out once for the many texts of one page."""
    lines = {_plain(line) for one in typed for line in one.splitlines()}
    pieces = frozenset(piece for line in lines if len(line) >= LEAST_TYPED_CHARS for piece in _pieces(line))
    return pieces, frozenset(filter(None, map(_number, lines)))


def _adds_to(longer: str, shorter: str) -> bool:
    """Whether ``longer`` is ``shorter`` with something put in at one place."""
    if len(longer) < len(shorter):
        return False
    alike = (one == other for one, other in zip(longer, shorter, strict=False))
    start = next((at for at, same in enumerate(alike) if not same), len(shorter))
    return longer.endswith(shorter[start:])


def _number(line: str) -> str:
    """The digits of ``line``, if it is a number and not too short a one."""
    digits = re.sub(_GROUPED, "", line)
    return digits if re.fullmatch(rf"[0-9]{{{LEAST_TYPED_DIGITS},}}", digits) else ""


def _plain(line: str) -> str:
    """``line`` with one space wherever it has several, or a plus beside one: an address writes either as the other."""
    one = re.sub(r"[\s+]+", lambda run: run[0] if run[0].strip("+") == "" else " ", line)
    return unicodedata.normalize("NFC", one).strip()


def _pieces(line: str) -> Iterator[str]:
    """``line`` in pieces, none of them too short to be replaced. One that began with a space would be looked for at
    each space of a long run."""
    starts = [at for at in range(0, len(line), LONGEST_TYPED_LINE) if at == 0 or len(line) - at > LEAST_TYPED_CHARS]
    return (line[start:end].strip() for start, end in zip(starts, [*starts[1:], None], strict=True))


@functools.lru_cache(maxsize=1)
def _pattern(pieces: frozenset[str]) -> re.Pattern[str]:
    """What finds any of ``pieces``, the longest first. Those that begin alike are told apart only after that."""
    rests = defaultdict(list)
    for piece in sorted(pieces, key=len, reverse=True):
        rests[piece[0]].append("".join(map(_written, piece[1:])))
    ways = (f"{_written(first)}(?:{'|'.join(rest)})" for first, rest in rests.items())
    return re.compile("|".join(ways), re.IGNORECASE)


@functools.lru_cache(maxsize=1)
def _numbers(numbers: frozenset[str]) -> re.Pattern[str]:
    """What finds any of ``numbers`` that is not part of a longer word or number."""
    ways = "|".join(_BETWEEN.join(number) for number in sorted(numbers, key=len, reverse=True))
    return re.compile(rf"(?:{_BEFORE})(?:{ways})(?!\w)")


@functools.cache
def _written(char: str) -> str:
    """Every way a page, an address, HTML or a snapshot may write ``char``."""
    if char.isspace():
        return r"(?:\s|\+|%(?:25)*2[0b]|&nbsp;)+"
    units = char.encode("utf-16-be", "surrogatepass")
    ways = [
        *([_QUOTED[char]] if char in _QUOTED else []),
        *([f"&{name};"] if (name := html.entities.codepoint2name.get(ord(char))) else []),
        "".join(f"%(?:25)*{byte:02x}" for byte in char.encode("utf-8", "surrogatepass")),
        "".join(rf"\\u{units[at : at + 2].hex()}" for at in range(0, len(units), 2)),
        f"&#0*{ord(char)};|&#x0*{ord(char):x};",
        re.escape(unicodedata.normalize("NFD", char)),
        re.escape(char),
    ]
    return f"(?:{'|'.join(dict.fromkeys(ways))})"
