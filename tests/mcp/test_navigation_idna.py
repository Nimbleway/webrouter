"""Regression tests for IDNA normalization, overlong hostnames, and non-canonical numeric IPv4 in NavigationPolicy."""

from __future__ import annotations

from dataclasses import replace

import pytest

from web_router.constants_urls import MAX_HOSTNAME_LENGTH, MSG_URL_AMBIGUOUS
from web_router.mcp import navigation
from web_router.mcp.navigation import NavigationPolicy

CDP = "ws://127.0.0.1:9333/devtools/browser/abc"

POLICY = replace(NavigationPolicy.for_session(CDP, allow_files=False), allow_private=True)


@pytest.mark.parametrize(
    "url",
    [
        "http://010.0.0.1/",
        "http://127.0.0.09/",
        "http://0169.254.169.254/",
        "http://2130706434:8000/",
        "http://0x08080808/",
    ],
)
def test_non_canonical_numeric_ipv4_hosts_are_refused_as_ambiguous(url: str) -> None:
    assert POLICY.refusal(url) == MSG_URL_AMBIGUOUS


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("http://169.254.169.254\u3002/latest/meta-data/", "cloud metadata endpoint"),
        (
            "http://\uff11\uff16\uff19.\uff12\uff15\uff14.\uff11\uff16\uff19.\uff12\uff15\uff14/latest/meta-data/",
            "cloud metadata endpoint",
        ),
        ("http://\uff4c\uff4f\uff43\uff41\uff4c\uff48\uff4f\uff53\uff54:9333/json", "debugging endpoint"),
        ("http://\uff11\uff12\uff17.\uff10.\uff10.\uff11:9333/json", "debugging endpoint"),
    ],
)
def test_idna_and_fullwidth_hosts_are_normalized_before_policy_checks(url: str, expected: str) -> None:
    reason = POLICY.refusal(url)
    assert reason is not None and expected in reason


def test_idna_fullwidth_cdp_port_bypass_is_refused_in_either_direction() -> None:
    policy = replace(
        NavigationPolicy.for_session("ws://127.0.0.1:9222/devtools/browser/abc", allow_files=False), allow_private=True
    )
    assert policy.refusal("http://\uff4c\uff4f\uff43\uff41\uff4c\uff48\uff4f\uff53\uff54:9222/json") == (
        "that is this browser session's own debugging endpoint"
    )
    assert policy.refusal("http://\uff11\uff12\uff17.\uff10.\uff10.\uff11:9222/json") == (
        "that is this browser session's own debugging endpoint"
    )

    idna_cdp = replace(
        NavigationPolicy.for_session(
            "ws://\uff4c\uff4f\uff43\uff41\uff4c\uff48\uff4f\uff53\uff54:9222/devtools/browser/abc", allow_files=False
        ),
        allow_private=True,
    )
    assert idna_cdp.refusal("http://127.0.0.1:9222/json") == ("that is this browser session's own debugging endpoint")


@pytest.mark.parametrize(
    "url",
    [
        "http://\u3002/",
        f"http://{'ä' * 64}.example/",
        f"http://{'a' * (MAX_HOSTNAME_LENGTH + 1)}.example/",
        f"http://{'ü.' * 100}example/",
        f"http://{'a' * 10000}\u00fc.example/",
    ],
)
def test_invalid_and_overlong_idna_hosts_are_refused_as_ambiguous(url: str) -> None:
    assert POLICY.refusal(url) == MSG_URL_AMBIGUOUS
    assert navigation._host_port(url) == (None, 80)


def test_idna_private_hosts_are_refused_when_private_urls_are_off() -> None:
    private_off = replace(POLICY, allow_private=False)
    for url in (
        "http://\uff4c\uff4f\uff43\uff41\uff4c\uff48\uff4f\uff53\uff54:8000/",
        "http://\uff11\uff12\uff17.\uff10.\uff10.\uff11:8000/",
    ):
        reason = private_off.refusal(url)
        assert reason is not None and "private" in reason


def test_host_port_normalizes_valid_idna_hosts_to_punycode() -> None:
    assert navigation._host_port("https://münchen.de/") == ("xn--mnchen-3ya.de", 443)
    assert navigation._host_port("http://\u3002/") == (None, 80)
