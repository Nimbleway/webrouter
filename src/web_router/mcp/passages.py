"""The parts of a long page that answer the request, so the first read carries them instead of only its start.

A page cut to the size cap keeps its first characters; what the agent asked about is often further down, so it pages
through the rest. Here the page's opening is kept for context, then the chunks that share the most rare words with the
request, in page order. Each gap says where the skipped text starts, so ``fetch_raw(text=true)`` can read it.
"""

from __future__ import annotations

import math
import re
from collections import Counter

from web_router.constants_fetch_raw import (
    MCP_VIEW_CHUNK_CHARS,
    MCP_VIEW_GAP,
    MCP_VIEW_LEAD_CHARS,
    MCP_VIEW_STOP_WORDS,
)
from web_router.constants_mcp_raw import MCP_MSG_RAW_HINT_GAP

_WORD = re.compile(r"[a-z0-9]+")
_URL = re.compile(r"https?://\S+")


def _terms(text: str) -> list[str]:
    return [w for w in _WORD.findall(text.lower()) if (len(w) > 2 or w.isdigit()) and w not in MCP_VIEW_STOP_WORDS]


def _chunks(text: str) -> list[tuple[int, int]]:
    """``text`` cut into spans of at most :data:`MCP_VIEW_CHUNK_CHARS` characters, at paragraph breaks or spaces."""
    spans, start = [], 0
    while start < len(text):
        end = min(len(text), start + MCP_VIEW_CHUNK_CHARS)
        if end < len(text):
            cut = text.rfind("\n\n", start, end)
            cut = cut if cut > start else text.rfind(" ", start, end)
            end = cut if cut > start else end
        spans.append((start, end))
        start = end
    return spans


def _chosen(spans: list[tuple[int, int]], scores: list[float], limit: int) -> set[int]:
    """The opening chunks, the best-scoring ones that still fit in ``limit``, then more of the start in the room left.

    Empty when no matching chunk past the opening fits: the page's start, cut as before, then shows more.
    """
    chosen: set[int] = set()
    used = 0
    for i, (a, b) in enumerate(spans):
        if a >= MCP_VIEW_LEAD_CHARS:
            break
        chosen.add(i)
        used += b - a
    opening = len(chosen)
    for i in sorted(range(opening, len(spans)), key=lambda i: -scores[i]):
        size = spans[i][1] - spans[i][0]
        if scores[i] > 0 and used + size <= limit:
            chosen.add(i)
            used += size
    if len(chosen) == opening:
        return set()
    for i in range(opening, len(spans)):
        if i in chosen:
            continue
        used += spans[i][1] - spans[i][0]
        if used > limit:
            break
        chosen.add(i)
    return chosen


def _gap(start: int, end: int) -> str:
    """What a view shows in place of ``start`` to ``end`` of the page."""
    return MCP_VIEW_GAP.format(skipped=end - start, hint=MCP_MSG_RAW_HINT_GAP.format(offset=start))


def relevant_view(text: str, request: str, limit: int, *, shown: int = 0) -> str | None:
    """``text`` reduced to at most about ``limit`` characters around what ``request`` asks; ``None`` when it fits
    already, nothing past its opening matches the request, or every part chosen is within the first ``shown``
    characters a plain cut shows, so the caller cuts it as before."""
    if len(text) <= limit:
        return None
    wanted = set(_terms(_URL.sub(" ", request)))
    spans = _chunks(text)
    if not wanted or len(spans) < 3:
        return None
    counts = [Counter(_terms(text[a:b])) for a, b in spans]
    df = Counter(term for c in counts for term in set(c) if term in wanted)
    idf = {term: math.log(1 + len(spans) / (1 + n)) for term, n in df.items()}
    scores = [sum(idf[t] * min(c[t], 3) for t in idf if t in c) for c in counts]
    if not any(scores):
        return None
    chosen = _chosen(spans, scores, limit)
    if not chosen or spans[max(chosen)][1] <= shown:
        return None
    parts, last = [], 0
    for i in sorted(chosen):
        a, b = spans[i]
        if a > last:
            parts.append(_gap(last, a))
        parts.append(text[a:b])
        last = b
    if last < len(text):
        parts.append(_gap(last, len(text)))
    return "".join(parts)
