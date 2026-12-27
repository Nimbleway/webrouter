"""Which provider names a call in Gateway mode may carry: one no Gateway serves is refused before anything is sent."""

from __future__ import annotations

from typing import Any

import pytest

from web_router import LiveDataSource, WebRouter
from web_router.client_gateway_transport import GatewayTransport
from web_router.exceptions import ConfigurationError

NEVER_SERVED = ["", "MAX", "exa:", ":fast", "exa:a:b", "max:deep", "{method}:", "{method}:max", "research:exa"]
NEVER_SERVED += ["local"]  # this machine's browser, which no Gateway can reach
AUTO_AT_A_LEVEL = ["auto:deep", "{method}:auto:deep"]
"""Served by search only: the other methods have no depth or effort for the level to set."""
PINNED = ["auto", "{method}:auto", "exa:new-mode", "{method}:exa", "{method}:exa:new-mode"]


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The provider of each call that reaches the transport."""
    seen: list[str] = []
    monkeypatch.setattr(GatewayTransport, "call", lambda self, *call: seen.append(call[3]))
    monkeypatch.setattr("web_router.client_requests.PreparedExtract.with_failures", lambda self, response: response)
    return seen


@pytest.mark.parametrize(
    ("method", "argument", "refused", "served"),
    [
        ("search", "q", NEVER_SERVED, PINNED + AUTO_AT_A_LEVEL),
        ("extract", ["https://a.com"], NEVER_SERVED + AUTO_AT_A_LEVEL, PINNED),
        ("answer", "q", NEVER_SERVED + AUTO_AT_A_LEVEL, PINNED),
        ("live_data", "pdp", NEVER_SERVED + PINNED, []),
    ],
)
def test_only_a_name_some_gateway_serves_is_sent(
    sent: list[str], method: str, argument: Any, refused: list[str], served: list[str]
) -> None:
    """A vendor or mode this library does not know is sent: the Gateway may know it."""
    call = getattr(WebRouter(gateway_url="https://gateway.example.com", api_key="wr-key"), method)
    for name in refused:
        with pytest.raises(ConfigurationError, match="A Gateway cannot serve"):
            call(argument, provider=name.format(method=method))
    assert sent == []
    names = [name.format(method=method) for name in ["new-vendor", *served]]
    for name in names:
        call(argument, provider=name)
    assert sent == names


def test_the_routers_default_and_a_sources_vendor_are_checked_too(sent: list[str]) -> None:
    router = WebRouter("max", gateway_url="https://gateway.example.com", api_key="wr-key")
    with pytest.raises(ConfigurationError, match="provider='max'"):
        router.search("q")
    with pytest.raises(ConfigurationError, match="provider='auto'"):
        router.live_data(LiveDataSource(name="pdp", provider="auto"))
    assert sent == []
