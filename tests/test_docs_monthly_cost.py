"""The monthly cost example quotes the price list the library ships, and stays in step with it.

``docs/monthly-cost.mdx`` multiplies each provider's per-search price by 10,000. When ``make prices`` changes a
price, this test fails until the page's row is updated too, so the worked example never quotes a stale figure.
"""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

from web_router import prices

PAGE = Path(__file__).resolve().parent.parent / "docs" / "monthly-cost.mdx"
SEARCHES = 10_000
ROW = re.compile(
    r"^\| `(?P<setup>[a-z0-9:-]+)` \| \$(?P<per>[0-9.]+) \| \$(?P<month>[0-9.,]+) \|",
    re.MULTILINE,
)


def _rows() -> list[re.Match[str]]:
    return list(ROW.finditer(PAGE.read_text(encoding="utf-8")))


TABLE = {"deepseek", "nimble:lite", "keenable", "nimble", "brave", "perplexity", "tavily", "exa"}
"""Every row the page's table holds, so a row reformatted out of the pattern fails rather than drops out."""


def test_the_page_has_every_row_of_its_price_table() -> None:
    setups = [row["setup"] for row in _rows()]
    assert len(setups) == len(TABLE)
    assert set(setups) == TABLE


def test_every_row_matches_the_price_list() -> None:
    for row in _rows():
        provider, _, mode = row["setup"].partition(":")
        listed = prices.estimate(provider, "search", mode or None)
        assert listed is not None, f"{row['setup']} has no search price in web_router.prices"
        assert Decimal(row["per"]) == Decimal(str(listed)), f"{row['setup']}: page says ${row['per']}, list ${listed}"
        month = Decimal(row["month"].replace(",", ""))
        assert month == Decimal(str(listed)) * SEARCHES, f"{row['setup']}: ${month} is not {SEARCHES} x ${listed}"
