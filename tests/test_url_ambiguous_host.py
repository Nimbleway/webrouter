"""``ambiguous_host``: the public form of the check every URL policy runs before it reads a host."""

from __future__ import annotations

import pytest

from web_router.routing.url_policy import ambiguous_host


@pytest.mark.parametrize(
    "url",
    ["https://a@b.test/", "https://b.test\\@c.test/", "https://%62.test/", " https://b.test/", "https://b .test/"],
)
def test_a_host_a_browser_could_read_differently_is_ambiguous(url: str) -> None:
    assert ambiguous_host(url)


@pytest.mark.parametrize("url", ["https://b.test/a\\b?next=x@y.test", "https://B.test./x?q=solar panels"])
def test_a_plain_host_is_not_ambiguous(url: str) -> None:
    assert not ambiguous_host(url)
