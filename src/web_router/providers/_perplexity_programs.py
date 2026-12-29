"""The pages a Perplexity agent read from inside a program, as its ``high`` effort does.

Such a run has no ``search_results`` or ``fetch_url_results`` output. Each
program's ``program_output`` item has a ``result``, JSON whose ``output`` lists
the texts the program printed. A search or fetch it printed is JSON again, with
the ``url`` of each page.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

from web_router.constants_perplexity import PERPLEXITY_OUTPUT_PROGRAM_OUTPUT


def printed_pages(output: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every page the run's programs printed, in order; text that is not JSON names no page."""
    return [
        page
        for item in output
        if item.get("type") == PERPLEXITY_OUTPUT_PROGRAM_OUTPUT
        for text in _printed_texts(item)
        for page in _pages_in(_parsed(text))
    ]


def _printed_texts(item: dict[str, Any]) -> list[Any]:
    result = _parsed(item.get("result"))
    printed = result.get("output") if isinstance(result, dict) else None
    return [part.get("text") for part in printed if isinstance(part, dict)] if isinstance(printed, list) else []


def _pages_in(value: Any) -> Iterator[dict[str, Any]]:
    """The pages in ``value``, at any depth: the program's own code decides how it nests them."""
    waiting = [value]
    while waiting:
        part = waiting.pop()
        if isinstance(part, dict):
            if page := _as_source(part):
                yield page
                continue
            part = list(part.values())
        if isinstance(part, list):
            waiting.extend(reversed(part))


def _as_source(page: dict[str, Any]) -> dict[str, Any] | None:
    """``page`` with its text under ``snippet``, or ``None`` when it has no address, or neither a title nor text.

    A search has its text under ``snippet``, a fetch under ``content``.
    """
    title, snippet, content = (_plain(page.get(key)) for key in ("title", "snippet", "content"))
    if not _plain(page.get("url")).startswith(("https://", "http://")) or not (title or snippet or content):
        return None
    rest = {key: value for key, value in page.items() if key != "content"}
    return {**rest, "title": title, "snippet": snippet or content}


def _plain(value: Any) -> str:
    """``value`` when it is text: a program can print anything under a page's names."""
    return value if isinstance(value, str) else ""


def _parsed(text: Any) -> Any:
    try:
        return json.loads(text)
    except (TypeError, ValueError, RecursionError):
        return None
