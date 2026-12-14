"""Dollar amounts shared by the benchmark's reports."""

from __future__ import annotations


def usd(value: float | None, digits: int = 2) -> str:
    """A known dollar amount at the requested precision, or an unavailable figure."""
    return "n/a" if value is None else f"${value:,.{digits}f}"
