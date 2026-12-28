"""Which provider names a call in Gateway mode may carry: one no Gateway serves is refused before anything is sent."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import Mock

import pytest

from web_router import AsyncWebRouter, LiveDataSource, WebRouter
from web_router.client_gateway_transport import AsyncGatewayTransport, GatewayTransport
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

    async def acall(self: AsyncGatewayTransport, *call: Any) -> None:
        seen.append(call[3])

    monkeypatch.setattr(GatewayTransport, "call", lambda self, *call: seen.append(call[3]))
    monkeypatch.setattr(AsyncGatewayTransport, "call", acall)
    monkeypatch.setattr("web_router.client_gateway.GatewayExtract.with_failures", lambda self, response: response)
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


def call_both(method: str, *args: Any, **options: Any) -> None:
    """Call ``method`` on the sync router in Gateway mode and on the async one."""
    gateway: dict[str, Any] = {"gateway_url": "https://gateway.example.com", "api_key": "wr-key"}
    getattr(WebRouter(**gateway), method)(*args, **options)
    asyncio.run(getattr(AsyncWebRouter(**gateway), method)(*args, **options))


@pytest.mark.parametrize(
    ("method", "argument"), [("search", "q"), ("extract", "https://a.com"), ("answer", "q"), ("live_data", "pdp")]
)
def test_vendor_is_read_as_provider(sent: list[str], method: str, argument: str) -> None:
    call_both(method, argument, vendor="EXA", vendor_options=None)
    assert sent == ["exa", "exa"]


@pytest.mark.parametrize(
    ("method", "options", "error", "message"),
    [
        ("search", {"vendor": "local"}, ConfigurationError, "vendor='local'"),
        ("search", {"vendor": object()}, ConfigurationError, "a backend object"),
        ("answer", {"vendor_options": {"a": 1}}, ConfigurationError, r"answer\(vendor_options=\)"),
        ("extract", {"optimize_for": "cost"}, ConfigurationError, r"extract\(optimize_for=\)"),
        ("search", {"vendor": "exa", "provider": "exa"}, TypeError, "not both"),
        ("search", {"vendr": "exa"}, TypeError, "vendr"),
        ("live_data", {"optimize_for": None}, TypeError, "optimize_for"),
    ],
)
def test_a_vendor_name_no_gateway_can_honour_is_refused_unsent(
    sent: list[str], method: str, options: dict[str, Any], error: type[Exception], message: str
) -> None:
    """Under the name the caller wrote; both names of one option, or an unknown one, fail as on a direct router."""
    for router in (WebRouter, AsyncWebRouter):
        gateway = router(gateway_url="https://gateway.example.com", api_key="wr-key")
        with pytest.raises(error, match=message):
            result = getattr(gateway, method)("https://a.com", **options)
            if router is AsyncWebRouter:
                asyncio.run(result)
    assert sent == []


@pytest.mark.parametrize("router", [WebRouter, AsyncWebRouter])
def test_vendor_options_and_solve_captchas_reach_the_local_browser_alone(router: Any) -> None:
    gateway = router(gateway_url="https://gateway.example.com", api_key="wr-key")
    gateway._browsers, gateway._transport = Mock(spec=gateway._browsers), Mock()
    opened = gateway.open_browser(vendor="local", vendor_options={"a": 1}, solve_captchas=True)
    if router is AsyncWebRouter:
        asyncio.run(opened)
    assert gateway._browsers.open_browser.call_args.kwargs == {"provider_options": {"a": 1}, "solve_captchas": True}
    assert gateway._transport.mock_calls == []


def test_the_routers_default_and_a_sources_vendor_are_checked_too(sent: list[str]) -> None:
    router = WebRouter("max", gateway_url="https://gateway.example.com", api_key="wr-key")
    with pytest.raises(ConfigurationError, match="vendor='max'"):
        router.search("q")
    with pytest.raises(ConfigurationError, match="vendor='auto'"):
        router.live_data(LiveDataSource(name="pdp", provider="auto"))
    assert sent == []


@pytest.mark.parametrize(
    ("default", "backend"),
    [("auto:fast", "auto"), ("exa:exa-instant", "exa"), ("search:exa:exa-instant", "exa")],
)
def test_a_defaults_mode_is_for_search_only(sent: list[str], default: str, backend: str) -> None:
    """As on a direct router, whose extract takes the default's backend and drops its mode."""
    router = WebRouter(default, gateway_url="https://gateway.example.com", api_key="wr-key")
    router.search("q")
    router.extract("https://a.com")
    router.answer("q")

    async def use_the_async_twin() -> None:
        twin = AsyncWebRouter(default, gateway_url="https://gateway.example.com", api_key="wr-key")
        await twin.search("q")
        await twin.extract("https://a.com")
        await twin.answer("q")

    asyncio.run(use_the_async_twin())
    assert sent == [default, backend, backend] * 2


@pytest.mark.parametrize("default", ["", "exa:", "exa:a:b", "search:exa:a:b"])
def test_a_malformed_default_is_refused_as_the_router_is_built(default: str) -> None:
    with pytest.raises(ConfigurationError, match="is not tool:vendor"):
        WebRouter(default, gateway_url="https://gateway.example.com", api_key="wr-key")
