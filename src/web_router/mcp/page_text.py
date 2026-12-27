"""What a browser session's page may put into an answer: none of the session's own values, and only so much text."""

from __future__ import annotations

import re
from typing import Any

from web_router.constants import MCP_REDACTED
from web_router.constants_mcp_browser import MCP_MSG_BROWSER_TEXT_CUT

_FINISHED_WORDS = re.compile(r".*[\s\"'<>]", re.DOTALL)  # up to the last character that ends a URL for the redactor
_LONGEST_WORD = 4096
"""An unfinished word past this is a page without spaces, and stays, unless it holds a URL."""


def replace_literals(value: Any, needles: list[str]) -> tuple[Any, int]:
    """``value`` with every one of ``needles`` in its strings redacted, and how many were."""
    if not needles:
        return value, 0
    if isinstance(value, str):
        count = 0
        for needle in needles:
            hits = value.count(needle)
            if hits:
                value = value.replace(needle, MCP_REDACTED)
                count += hits
        return value, count
    if isinstance(value, dict):
        total = 0
        cleaned: dict[Any, Any] = {}
        for key, item in value.items():
            cleaned[key], count = replace_literals(item, needles)
            total += count
        return cleaned, total
    if isinstance(value, (list, tuple)):
        items = [replace_literals(item, needles) for item in value]
        cleaned_items = [item for item, _ in items]
        return (tuple(cleaned_items) if isinstance(value, tuple) else cleaned_items), sum(n for _, n in items)
    return value, 0


def cut_text(value: str | dict[str, Any], limit: int) -> str | dict[str, Any]:
    """``value`` with about ``limit`` characters of text, in all: a string that passes it says that it was cut.

    A string no longer than that notice stays whole, since cutting it would save nothing.

    The word the cut falls in is dropped whole: half of a URL or a key can hide from the redactor what makes it one.
    """
    if isinstance(value, dict):
        kept: dict[str, Any] = {}
        for name, item in value.items():
            kept[name] = cut_text(item, limit) if isinstance(item, str) else item
            limit = max(limit - len(item), 0) if isinstance(item, str) else limit
        return kept
    if len(value) <= max(limit, len(MCP_MSG_BROWSER_TEXT_CUT)):
        return value
    text = value[:limit]
    finished = _FINISHED_WORDS.match(text)
    start = finished.end() if finished else 0
    if len(text) - start < _LONGEST_WORD or text.find("://", start) >= 0:
        text = text[:start]
    return text + MCP_MSG_BROWSER_TEXT_CUT
