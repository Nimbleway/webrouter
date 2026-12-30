"""A ``high`` effort run whose searches ran inside programs, trimmed from the live call made on 2026-12-24."""

from __future__ import annotations

import json
from typing import Any

PROGRAM_TEXT = "The latest stable version is **SQLite 3.55.0**, released on **December 7, 2026**. [web:0]"

SEARCHED = [
    {
        "date": "2026-03-20",
        "domain": "sqlite.org",
        "last_updated": "2026-12-08",
        "snippet": "History Of SQLite Releases |2026-12-07|3.55.0|",
        "title": "History Of SQLite Releases",
        "url": "https://sqlite.org/chronology.html",
    },
    {
        "date": "2026-12-07",
        "domain": "sqlite.org",
        "last_updated": "2026-12-08",
        "snippet": "2026-12-07 - Version 3.55.0",
        "title": "Recent SQLite News",
        "url": "https://sqlite.org/news.html",
    },
]
"""What ``tools.search_web`` returned to the program."""

FETCHED = [
    {
        "content": "|Version|Release date| |SQLite 3.55.0|2026-12-07|",
        "is_cached": True,
        "is_paywall": False,
        "published_date": "2026-12-07",
        "title": "SQLite Release 3.55.0 On 2026-12-07",
        "url": "https://www.sqlite.org/releaselog/3_55_0.html",
    },
    {
        "content": "2026-12-07 - Version 3.55.0",
        "is_cached": True,
        "is_paywall": False,
        "title": "Recent SQLite News",
        "url": "https://sqlite.org/news.html",
    },
]
"""What ``tools.fetch_url`` returned to the program."""


def program_output(*texts: str) -> dict[str, Any]:
    """One program's output item: ``result`` is JSON holding each text the program printed."""
    printed = [{"type": "text", "text": text} for text in texts]
    return {
        "type": "program_output",
        "id": "progout_1",
        "call_id": "call_1",
        "status": "completed",
        "result": json.dumps({"format": "code_mode/v1", "output": printed}),
    }


def program_run(*outputs: dict[str, Any]) -> list[dict[str, Any]]:
    """The ``output`` of a run: a program before each of its outputs, then the answer."""
    program = {"type": "program", "id": "prog_1", "call_id": "call_1", "code": "text(JSON.stringify(r));"}
    message = {
        "type": "message",
        "role": "assistant",
        "status": "completed",
        "content": [{"type": "output_text", "text": PROGRAM_TEXT, "annotations": []}],
    }
    return [*(item for output in outputs for item in (program, output)), message]
