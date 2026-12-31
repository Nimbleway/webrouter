"""The passages of a search's results that match its request, inside a set room.

No model and no network: passages are ranked by the request's words (BM25), less what the ones already picked say.
"""

from __future__ import annotations

import heapq
import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from web_router.constants_search_passages import (
    BM25_B,
    BM25_K1,
    PASSAGE_LEAST_ROOM,
    PASSAGE_NOVELTY,
    PASSAGE_RANK_WEIGHT,
    PASSAGE_STOP_WORDS,
)

_WORD = re.compile(r"[a-z0-9][a-z0-9.]*[a-z0-9]|[a-z0-9]|[^\W\d_a-z]{2,}")  # the last: words of other scripts
_ENDING = re.compile(r"(ings?|ed|es|s|ly)$")
_BREAK = re.compile(r"(\n+|(?<=[.!?])\s+)")


@dataclass(frozen=True)
class Passage:
    """One passage of one page, and how well it matches the request."""

    page: int
    place: int
    text: str
    words: frozenset[str]
    match: float

    def gain(self, seen: set[str]) -> float:
        """Its match, less the share of its words already picked."""
        return self.match * (1 - PASSAGE_NOVELTY * len(self.words & seen) / max(1, len(self.words)))


def scored_passages(request: str, pages: Sequence[tuple[str, str]], chars: int) -> list[Passage]:
    """Every passage of ``pages``, each a title and its text, best page first, with how well it matches ``request``.

    A passage is about ``chars`` long. BM25 over the request's words, and a little for its page's rank. Empty when no
    page has any of those words.
    """
    rows = [
        (page, place, text, _words(f"{title} {text}"))
        for page, (title, body) in enumerate(pages)
        for place, text in enumerate(_split(body, chars))
    ]
    holding = Counter(word for *_, words in rows for word in set(words))
    rarity = {
        word: math.log(1 + (len(rows) - holding[word] + 0.5) / (holding[word] + 0.5))
        for word in set(_words(request))
        if word in holding
    }
    if not rarity:
        return []
    average = sum(len(words) for *_, words in rows) / len(rows)

    def match(page: int, words: list[str]) -> float:
        counts = Counter(words)
        length = BM25_K1 * (1 - BM25_B + BM25_B * (len(words) or 1) / average)
        shared = (word for word in rarity if word in counts)
        found = sum(rarity[word] * counts[word] * (BM25_K1 + 1) / (counts[word] + length) for word in shared)
        return found + PASSAGE_RANK_WEIGHT / (1 + page)

    return [Passage(page, place, text, frozenset(words), match(page, words)) for page, place, text, words in rows]


def picked_texts(found: Sequence[Passage], pages: int, room: int) -> list[str]:
    """For each of ``pages`` pages, its passages picked from ``found``, in reading order, in about ``room`` in all."""
    picked = sorted(_picked(found, room), key=lambda passage: passage.place)
    return ["\n".join(passage.text for passage in picked if passage.page == page) for page in range(pages)]


def _picked(found: Sequence[Passage], room: int) -> list[Passage]:
    """The best passage of each page, then those that add most to the ones already picked, while they fit ``room``."""
    seen: set[str] = set()
    picked: list[Passage] = []
    shown: set[int] = set()
    waiting = [(False, -math.inf, n) for n in range(len(found))]  # each gets its place when it is first looked at
    while waiting:
        n = heapq.heappop(waiting)[-1]
        passage = found[n]
        now = (passage.page in shown, -passage.gain(seen), n)
        cost = len(passage.text) + 1
        if waiting and now > waiting[0]:  # not looked at yet, or a pick since put it back: another may be better
            heapq.heappush(waiting, now)
        elif cost <= room:
            room -= cost
            picked.append(passage)
            shown.add(passage.page)
            seen.update(passage.words)
        elif room < PASSAGE_LEAST_ROOM:
            break
    return picked


def _words(text: str) -> list[str]:
    """``text``'s words without stop words or their commonest endings."""
    words = (word for word in _WORD.findall(text.lower()) if word not in PASSAGE_STOP_WORDS)
    return [_ENDING.sub("", word) if len(word) > 4 else word for word in words]


def _split(text: str, chars: int) -> list[str]:
    """``text`` as passages: sentences and lines, joined as they stood up to about ``chars``."""
    out: list[str] = []
    passage, gap = "", ""
    parts = _BREAK.split(text)
    for part, after in zip(parts[::2], [*parts[1::2], ""], strict=True):
        sentence = part.strip()
        while len(sentence) > chars * 2:
            out += [passage] if passage else []
            passage = ""
            end = sentence.rfind(" ", 0, chars + 1)
            end = end if end > 0 else chars  # some scripts put no space between words
            out.append(sentence[:end])
            sentence = sentence[end:].lstrip()
        if passage and len(passage) + len(sentence) > chars:
            out.append(passage)
            passage = sentence
        elif sentence:
            passage = f"{passage}{gap}{sentence}" if passage else sentence
        gap = "\n" if "\n" in after else " "
    return out + ([passage] if passage else [])
