"""The authority-ambiguity refusal: ``urlsplit`` and a browser must not read a different host.

In an http(s) authority a backslash ends the host for a WHATWG browser (it is a ``/``), an ``@``
brings userinfo and a ``%`` is decoded, so ``http://169.254.169.254\\@example.com/`` is the
metadata host to a browser but ``example.com`` to ``urlsplit``. Such a URL is refused before admission.
"""

from __future__ import annotations

import pytest

from web_router.mcp.navigation import NavigationPolicy

CDP = "ws://127.0.0.1:9333/devtools/browser/abc"

POLICY = NavigationPolicy.for_session(CDP, allow_files=False)


@pytest.mark.parametrize(
    "url",
    [
        "http://169.254.169.254\\@example.com/",
        "http://127.0.0.1:9333\\@example.com/",
        "http://169.254.169.254%2f@example.com/",
        "http://example.com@169.254.169.254/",
        "http://169.254.169.254/ ",
    ],
)
def test_an_ambiguous_authority_is_refused(url: str) -> None:
    assert POLICY.refusal(url) == "a browser could read the host differently from how it is checked"


def test_a_socket_may_not_open_to_an_ambiguous_authority() -> None:
    assert POLICY.refusal("wss://example.com\\@evil.test/", websocket=True) is not None


def test_an_unambiguous_host_stays_allowed() -> None:
    assert POLICY.refusal("https://example.com/path@2x") is None


def test_a_space_in_a_query_is_allowed_but_an_authority_trick_is_not() -> None:
    # A space in a query cannot move the host boundary, so the address reaches the browser;
    # a backslash or @ in the authority can, and is still refused before any navigation.
    assert POLICY.refusal("https://example.com/search?q=solar panels") is None
    for url in ("http://169.254.169.254\\@example.com/", "http://127.0.0.1:9333\\@example.com/"):
        assert POLICY.refusal(url) == "a browser could read the host differently from how it is checked"


# --- IDNA and non-canonical numeric IPv4 (issue #510) ------------------------------------

@pytest.mark.parametrize(
    "url",
    [
        "http://169.254.169.254\u3002/latest/meta-data/",
        "http://\uff11\uff16\uff19.\uff12\uff15\uff14.\uff11\uff16\uff19.\uff12\uff15\uff14/latest/meta-data/",
        "http://\uff4c\uff4f\uff43\uff41\uff4c\uff48\uff4f\uff53\uff54:9222/json",
        "http://\uff11\uff12\uff17.\uff10.\uff10.\uff11:9222/json",
        "http://010.0.0.1/",
        "http://127.0.0.09:9222/json",
    ],
)
def test_navigation_policy_refuses_idna_and_non_canonical_numeric_hosts(url: str) -> None:
    policy = NavigationPolicy(cdp_host="127.0.0.1", cdp_port=9222, allow_private=False)
    assert policy.refusal(url) is not None


def test_navigation_policy_refuses_fullwidth_cdp_even_when_private_allowed() -> None:
    policy = NavigationPolicy(cdp_host="127.0.0.1", cdp_port=9222, allow_private=True)
    assert policy.refusal("http://\uff4c\uff4f\uff43\uff41\uff4c\uff48\uff4f\uff53\uff54:9222/json") is not None
    assert policy.refusal("http://169.254.169.254\u3002/latest/meta-data/") is not None


def test_navigation_policy_allows_public_idn_domain() -> None:
    policy = NavigationPolicy(cdp_host="127.0.0.1", cdp_port=9222, allow_private=False)
    assert policy.refusal("https://b\u00fccher.example/path") is None
