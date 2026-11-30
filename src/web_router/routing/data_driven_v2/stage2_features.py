"""Request features read only by the search-vs-research model of :mod:`.tool_choice`: the shape of the ask.

Kept apart from features.py, which the tool table reads. Same rules: regexes and counts over the request text,
short categorical strings.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from web_router.routing.data_driven_v2.features_more import FEATURES as BASE

IGNORE = re.IGNORECASE
FIELD_LIST_RE = re.compile(
    r"[:\-–—]\s*([^.?!]{3,})|\b(?:with|giving|including|showing|stating|and its|and their)\s+([^.?!]{3,})",  # noqa: RUF001
    IGNORE,
)
DATE_RANGE_RE = re.compile(
    r"\bbetween\b.{1,60}\band\b|\bsince\s+(?:\d{4}|january|february|march|april|may|june|july|august|september|october|november|december)"
    r"|\bfrom\b.{1,40}\b(?:through|to|until)\b.{1,30}\d{4}|\bthrough\b\s+\S*\d|\bover the (?:past|last)\b",
    IGNORE,
)
TABLE_ASK_RE = re.compile(r"\b(table|spreadsheet|csv|markdown|matrix|columns?)\b", IGNORE)
EACH_EVERY_RE = re.compile(
    r"\b(each|every|per|for all|all the|all of the|complete list|full list|exhaustive)\b",
    IGNORE,
)
HOP_RE = re.compile(
    r"\b(then|and then|after that|followed by|also|in addition|as well as|compare|versus|vs\.?)\b",
    IGNORE,
)
SINGLE_FACT_RE = re.compile(
    r"^(?:as of [^,]+,\s*)?(what|who|which|when|where|how many|how much|in what|on what)\b"
    r"(?!.*\b(each|every|all|list)\b)",
    IGNORE,
)


def _yes(pattern: re.Pattern[str], text: str) -> str:
    return "yes" if pattern.search(text) else "no"


def n_fields(row: dict[str, Any]) -> str:
    best = 0
    for m in FIELD_LIST_RE.finditer(row["query"]):
        seg = m.group(1) or m.group(2) or ""
        best = max(best, len(re.split(r",|\band\b|;", seg)))
    return "0" if best <= 1 else ("2" if best == 2 else "3+")


def sentences(row: dict[str, Any]) -> str:
    n = len([s for s in re.split(r"(?<=[.?!])\s+", row["query"].strip()) if len(s.split()) > 2])
    return "1" if n <= 1 else ("2" if n == 2 else "3+")


def words(row: dict[str, Any]) -> str:
    n = len(row["query"].split())
    return "<15" if n < 15 else "<30" if n < 30 else "<60" if n < 60 else "60+"


STAGE2_FEATURES: dict[str, Callable[[dict[str, Any]], str]] = {
    "n_fields": n_fields,
    "date_range": lambda r: _yes(DATE_RANGE_RE, r["query"]),
    "table_ask": lambda r: _yes(TABLE_ASK_RE, r["query"]),
    "each_every": lambda r: _yes(EACH_EVERY_RE, r["query"]),
    "hops": lambda r: str(min(len(HOP_RE.findall(r["query"])), 2)),
    "single_fact": lambda r: _yes(SINGLE_FACT_RE, r["query"].strip()),
    "sentences": sentences,
    "words": words,
}
ALL_FEATURES: dict[str, Callable[[dict[str, Any]], str]] = {**BASE, **STAGE2_FEATURES}


def featurize(query: str, names: list[str]) -> dict[str, str]:
    row: dict[str, Any] = {"query": query, "target_url": None}
    return {n: ALL_FEATURES[n](row) for n in names}
