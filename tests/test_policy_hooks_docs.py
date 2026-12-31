"""Every public router method either runs policy hooks or is named where the docs list what is not checked."""

from __future__ import annotations

import inspect
import re
from pathlib import Path

import pytest

from web_router import AsyncWebRouter, WebRouter

PAGE = Path(__file__).parents[1] / "docs" / "policy-hooks.mdx"
CHECKED = {
    "search", "extract", "answer", "research", "browse", "run", "plan", "submit_research", "submit_browse",
    "submit_planned", "reattach_research", "reattach_browse",
}  # fmt: skip
SEND_NOTHING = {
    "aclose", "close", "budget", "estimate", "log_spend", "warmup", "keeping_vendor_credentials_of",
    "vendor_credential_source", "data_apis", "data_api", "data_api_endpoint", "find_data_api_endpoints",
    "vendors", "vendor", "vendor_endpoint", "find_vendor_endpoints",
}  # fmt: skip
"""Lookups and settings: nothing reaches a backend, so there is nothing to check."""


def _not_checked() -> set[str]:
    section = PAGE.read_text().split("## What is not checked", 1)[1].split("\n## ", 1)[0]
    return set(re.findall(r"`(\w+)", section))


@pytest.mark.parametrize("router", [WebRouter, AsyncWebRouter])
def test_every_public_method_is_checked_or_listed_as_not_checked(router: type) -> None:
    public = {name for name, value in inspect.getmembers(router) if not name.startswith("_") and callable(value)}
    public -= {name for name in public if name.startswith("get_") and name.endswith("_provider")}  # lookups too

    assert public - CHECKED - SEND_NOTHING - _not_checked() == set()
