from __future__ import annotations

import traceback
from typing import Any

KEY = "synthetic-context-quote'\\key"
DESCRIPTION = "Search description"


def _hit(code: Any = "SUCCESS", passages: list[str] | None = None) -> dict[str, Any]:
    return {
        "url": "https://example.com/source",
        "title": "Source",
        "description": DESCRIPTION,
        "highlights": {"code": code, "highlights": passages or []},
    }


def _config(url: str, timeout: float = 2) -> dict[str, Any]:
    return {"context": {"api_key": KEY, "base_url": url, "timeout": timeout, "trust_env": False}}


def _assert_safe(error: BaseException) -> None:
    text = "".join(traceback.format_exception(error))
    assert KEY not in text and repr(KEY)[1:-1] not in text
    assert error.__cause__ is None and error.__context__ is None
