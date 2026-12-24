"""docs/names.mdx lists the names and options the methods really take."""

from __future__ import annotations

import inspect
import re
from pathlib import Path

import pytest

import web_router
from web_router import WebRouter

PAGE = (Path(__file__).parents[1] / "docs/names.mdx").read_text(encoding="utf-8")


@pytest.mark.parametrize("tool", ["Search", "Extract", "Answer", "Research", "Browse"])
def test_the_options_listed_are_the_methods_own(tool: str) -> None:
    row = re.search(rf"^\| {tool} \| (`.*(?:timeout|budget).*) \|$", PAGE, re.MULTILINE)
    assert row is not None
    listed = set(re.findall(r"`(\w+)`", row.group(1))) - {"max"}
    taken = set(inspect.signature(getattr(WebRouter, tool.lower())).parameters)
    assert listed <= taken
    assert "max_age" in listed or "max_age" not in taken, "the cache's option is the library's own"


def test_the_class_names_listed_are_exported() -> None:
    names = re.findall(r"`((?:All)?Vendors?\w+|NoAnswerVendorError)`", PAGE)
    assert names and all(hasattr(web_router, name) for name in names)
