"""``ambiguous_host``: the public form of the check every URL policy runs before it reads a host."""

from __future__ import annotations

import pytest

from web_router.routing.url_policy import ambiguous_host


def test_a_host_a_browser_could_read_differently_is_ambiguous() -> None:
    assert ambiguous_host(" https://b.test/")


@pytest.mark.parametrize("url", ["https://b.test/a\\b?next=x@y.test", "https://B.test./x?q=solar panels"])
def test_a_plain_host_is_not_ambiguous(url: str) -> None:
    assert not ambiguous_host(url)
