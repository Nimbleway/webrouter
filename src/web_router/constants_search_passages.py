"""How a search picks the passages it shows of results too long to show whole."""

from __future__ import annotations

from typing import Final

MCP_MSG_EXCERPTS: Final = "These are excerpts from the pages."
"""Said once when text was left out of a search's results, in place of a mark on each."""

PASSAGE_SIZES: Final = (400, 200, 100)
"""About how long one passage is, in characters: whole sentences and lines joined up to this. The next size down is
tried when a passage of each result does not fit."""

PASSAGE_LEAST_ROOM: Final = 200
"""Below this many characters left, no further passage is tried."""

PASSAGE_NOVELTY: Final = 0.5
"""How much of a passage's match is lost when every word in it was already picked."""

PASSAGE_RANK_WEIGHT: Final = 0.5
"""What the first result's passages gain for its rank; the second's gain half of it, the third's a third."""

BM25_K1: Final = 1.2
BM25_B: Final = 0.6

PASSAGE_STOP_WORDS: Final = frozenset(
    [
        "a",
        "an",
        "the",
        "of",
        "in",
        "on",
        "at",
        "for",
        "to",
        "from",
        "by",
        "with",
        "and",
        "or",
        "is",
        "are",
        "was",
        "were",
        "be",
        "as",
        "that",
        "this",
        "it",
        "its",
        "which",
        "who",
        "whom",
        "what",
        "when",
        "where",
        "how",
        "did",
        "do",
        "does",
        "has",
        "have",
        "had",
        "search",
        "web",
        "find",
        "read",
        "list",
        "all",
        "any",
        "their",
        "his",
        "her",
        "than",
        "then",
        "into",
        "over",
        "under",
        "per",
        "about",
        "using",
        "use",
        "give",
        "return",
        "each",
        "other",
    ]
)
"""Words that say nothing of what a request is about, among them those an agent words a request with."""
