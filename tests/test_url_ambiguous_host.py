"""``ambiguous_host``: the public form of the check every URL policy runs before it reads a host."""

from __future__ import annotations

import pytest

from web_router.routing.url_policy import ambiguous_host


def test_a_host_a_browser_could_read_differently_is_ambiguous() -> None:
    assert ambiguous_host(" https://b.test/")


@pytest.mark.parametrize("dropped", ["\t", "\r", "\n"])
def test_a_tab_or_line_break_between_the_slashes_cannot_hide_the_authority(dropped: str) -> None:
    # A browser and urlsplit drop it and read an authority: 169.254.169.254 to the one, b.test to the other.
    assert ambiguous_host(f"http:/{dropped}/169.254.169.254\\@b.test/")


@pytest.mark.parametrize(
    "url", ["https://b.test/a\\b?next=x@y.test", "https://B.test./x?q=solar panels", "https://b.test/a\tb"]
)
def test_a_plain_host_is_not_ambiguous(url: str) -> None:
    assert not ambiguous_host(url)
