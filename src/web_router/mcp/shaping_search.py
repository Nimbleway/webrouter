"""A search's results shaped around the request they answer, not each cut to its first characters."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from web_router.constants_search_passages import MCP_MSG_EXCERPTS, PASSAGE_SIZES
from web_router.mcp.search_passages import picked_texts, scored_passages
from web_router.mcp.shaping import max_response_chars, shape_search
from web_router.mcp.shaping_fit import render
from web_router.types import SearchResponse


def shape_matching(response: SearchResponse, handle: str, request: str, *, budget: int) -> dict[str, Any]:
    """``response`` in the room :func:`shape_search` has, showing of each result the passages that match ``request``.

    Every result keeps its address, title and place. Shaped as :func:`shape_search` does when there is nothing to
    pick: it cuts no result, no word of the request is in them, there is a written answer, or some do not fit at all.
    So too when even the shortest passage of each does not fit, so that no result is left without its text.
    """
    plain = shape_search(response, handle, budget=budget)
    cut = [row.get("content", "") for row in plain.get("results", [])] != [r.content for r in response.results]
    if response.answer or plain["truncated"] or not cut:
        return plain
    for chars in PASSAGE_SIZES:
        if shaped := _matching(response, handle, request, chars, budget):
            return shaped
    return plain


def _matching(response: SearchResponse, handle: str, request: str, chars: int, budget: int) -> dict[str, Any] | None:
    """``response`` with its best passages of about ``chars``; ``None`` when that leaves a result without its text."""
    pages = [(result.title, result.content) for result in response.results]
    found = scored_passages(request, pages, chars)
    room = budget - len(render(_excerpts(response, handle, [""] * len(pages)))) if found else 0
    while room > 0:
        texts = picked_texts(found, len(pages), room)
        shaped = _excerpts(response, handle, texts)
        over = len(render(shaped)) - budget
        if over <= 0:
            return shaped if all(texts[passage.page] for passage in found) else None
        room -= over  # keys, quotes and line breaks take room of their own once serialized
    return None


def _excerpts(response: SearchResponse, handle: str, texts: Sequence[str]) -> dict[str, Any]:
    """``response`` with ``texts`` as its results' text, none of it cut, and one line that says they are excerpts."""
    results = [
        result.model_copy(update={"content": text}) for result, text in zip(response.results, texts, strict=True)
    ]
    # Each result's share of this is more than all the text together, so nothing is cut.
    room = (len(texts) + 1) * (sum(map(len, texts)) + max_response_chars())
    shaped = shape_search(response.model_copy(update={"results": results}), handle, budget=room)
    return {**shaped, "note": MCP_MSG_EXCERPTS}
