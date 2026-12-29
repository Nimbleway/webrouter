"""docs/names.mdx lists the names and options the methods really take."""

from __future__ import annotations

import inspect
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

import web_router
from web_router import WebRouter
from web_router.client_names import CallNames, WebCallNames
from web_router.types_vendor import VendorNames

PAGE = (Path(__file__).parents[1] / "docs/names.mdx").read_text(encoding="utf-8")


def _options(method: Callable[..., Any]) -> set[str]:
    """The options ``method`` takes: its parameters, and the keys of the ``**names`` it unpacks."""
    parameters = inspect.signature(method).parameters
    unpacked = re.fullmatch(r"Unpack\[(\w+)\[\w+\]\]", parameters["names"].annotation)
    assert unpacked is not None
    names = {"CallNames": CallNames, "VendorNames": VendorNames, "WebCallNames": WebCallNames}
    return set(parameters) | names[unpacked[1]].__optional_keys__


@pytest.mark.parametrize("tool", ["Search", "Extract", "Answer", "Research", "Browse"])
def test_the_options_listed_are_the_methods_own(tool: str) -> None:
    row = re.search(rf"^\| {tool} \| (`.*(?:timeout|budget).*) \|$", PAGE, re.MULTILINE)
    assert row is not None
    listed = set(re.findall(r"`(\w+)`", row.group(1))) - {"max"}
    taken = _options(getattr(WebRouter, tool.lower()))
    assert listed <= taken
    assert "max_age" in listed or "max_age" not in taken, "the cache's option is the library's own"


def test_the_class_names_listed_are_exported() -> None:
    names = re.findall(r"`((?:All)?Vendors?\w+|NoAnswerVendorError)`", PAGE)
    assert names and all(hasattr(web_router, name) for name in names)
