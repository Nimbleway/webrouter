"""Which addresses a policy that names ``sites`` opens."""

from __future__ import annotations

import pytest

from web_router.mcp.navigation import NavigationPolicy

POLICY = NavigationPolicy(sites=("example.com", "xn--bcher-kva.example"))


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/",
        "https://EXAMPLE.com.:8443/a?b",
        "http://www.example.com/",
        "https://xn--bcher-kva.example/",
        "https://www.b\u00fccher.example/",
        "about:blank",
    ],
)
def test_a_page_opens_on_a_named_site_and_its_subdomains(url: str) -> None:
    assert POLICY.refusal(url) is None


@pytest.mark.parametrize(
    "url",
    [
        "https://badexample.com/",
        "https://example.com.evil.test/",
        "http://192.0.2.1/",
        "https://ex\u0430mple.com/",  # a Cyrillic letter that looks like an "a"
        "https://\u0301.example.com/",  # a name no browser opens
    ],
)
def test_a_page_anywhere_else_is_refused_naming_the_sites(url: str) -> None:
    assert "example.com, xn--bcher-kva.example" in (POLICY.refusal(url) or "")
    assert NavigationPolicy().refusal(url) is None


def test_a_named_site_opens_no_address_that_is_refused_anyway() -> None:
    policy = NavigationPolicy(sites=("google.internal",))
    assert "metadata" in (policy.refusal("http://metadata.google.internal/") or "")
