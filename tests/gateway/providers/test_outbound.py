"""Vendor calls leave through the process's proxy and trust its CA, and a proxy password is never shown."""

from __future__ import annotations

import base64
import logging
import os
import traceback
from collections.abc import AsyncIterator
from pathlib import Path

import certifi
import pytest

pytest.importorskip("cryptography")
from tests.gateway.providers.proxy_net import ProxyNet, block_egress, proxy_net
from web_router import AllProvidersFailedError, AsyncWebRouter, ProviderError, WebRouterError
from web_router_gateway.config import GatewayConfig
from web_router_gateway.errors import GatewayConfigError
from web_router_gateway.providers import LoopCloser, Route, gateway_pool

PASSWORD = "s3cret-proxy"
BASIC = base64.b64encode(f"user:{PASSWORD}".encode()).decode()
VARIABLES = ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "NO_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR")


@pytest.fixture(autouse=True)
def offline(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """In place of the shared fixture, which refuses loopback too: the hosts tried without the proxy."""
    for name in VARIABLES:
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.lower(), raising=False)
    return block_egress(monkeypatch)


@pytest.fixture
async def net(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, offline: list[str]) -> AsyncIterator[ProxyNet]:
    async with proxy_net(tmp_path) as running:
        port = running.proxy.sockets[0].getsockname()[1]
        monkeypatch.setenv("HTTPS_PROXY", f"http://user:{PASSWORD}@127.0.0.1:{port}")
        monkeypatch.setenv("SSL_CERT_FILE", str(running.ca))
        yield running


@pytest.fixture
async def router(net: ProxyNet, config: GatewayConfig, environ: dict[str, str]) -> AsyncIterator[AsyncWebRouter]:
    """A pooled router. It builds its HTTP clients on the first call, so a test may still change the variables."""
    closer = LoopCloser()
    pool = gateway_pool(config, environ, closer)
    with pool.lease(Route("main")) as leased:
        yield leased
    pool.close()
    await closer.wait()


async def test_backends_and_data_apis_go_through_the_proxy(
    net: ProxyNet, router: AsyncWebRouter, offline: list[str], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)

    found = await router.search("q", provider="tavily")
    checked = await router.call_data_api("datadog.auth.validate")

    assert [result.url for result in found.results] == ["https://example.com/"]
    assert checked.data["valid"] is True
    assert net.called == [b"api.tavily.com:443", b"api.datadoghq.com:443"]
    assert all(BASIC.encode() in head for head in net.tunnels)
    assert offline == []
    assert "CONNECT" in caplog.text  # the HTTP client's own debug log is on
    assert PASSWORD not in caplog.text and BASIC not in caplog.text


@pytest.mark.parametrize("entry", ["other.test, api.tavily.com", "tavily.com", ".tavily.com"])
async def test_a_bypassed_host_is_called_directly(
    net: ProxyNet, router: AsyncWebRouter, offline: list[str], monkeypatch: pytest.MonkeyPatch, entry: str
) -> None:
    monkeypatch.setenv("NO_PROXY", entry)

    with pytest.raises(ProviderError):  # direct egress is blocked
        await router.search("q", provider="tavily")

    assert set(offline) == {"api.tavily.com"}
    assert net.called == []


@pytest.mark.parametrize("entry", ["*.tavily.com", ".api.tavily.com", "0.0.0.0/0"])
async def test_an_entry_that_does_not_match_leaves_the_host_on_the_proxy(
    net: ProxyNet, router: AsyncWebRouter, offline: list[str], monkeypatch: pytest.MonkeyPatch, entry: str
) -> None:
    monkeypatch.setenv("NO_PROXY", entry)

    await router.search("q", provider="tavily")

    assert net.called == [b"api.tavily.com:443"]
    assert offline == []


async def test_a_certificate_no_trusted_ca_signed_is_refused(
    net: ProxyNet, router: AsyncWebRouter, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SSL_CERT_FILE")

    with pytest.raises(ProviderError, match="CERTIFICATE_VERIFY_FAILED"):
        await router.search("q", provider="tavily")


@pytest.mark.parametrize("provider", ["tavily", None])
@pytest.mark.parametrize(
    ("greeting", "kind"),
    [(None, "unreachable"), (b"HTTP/1.1 407 Proxy Authentication Required\r\n\r\n", "network_blocked")],
    ids=["stopped", "refusing"],
)
async def test_a_stopped_or_refusing_proxy_fails_the_call(
    net: ProxyNet, router: AsyncWebRouter, offline: list[str], greeting: bytes | None, kind: str, provider: str | None
) -> None:
    if greeting is None:
        net.proxy.close()
    else:
        net.greeting = greeting

    with pytest.raises(WebRouterError) as raised:
        await router.search("q", provider=provider)

    error = raised.value
    failures = error.failures.values() if isinstance(error, AllProvidersFailedError) else [error]
    assert {getattr(failure, "kind", None) for failure in failures} == {kind}
    assert offline == []
    assert PASSWORD not in str(error) and BASIC not in str(error)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("HTTPS_PROXY", "http://user:pasted/word@proxy.test:3128"),
        ("https_proxy", "user:pasted#word@proxy.test:3128"),
        ("HTTP_PROXY", "http://proxy.test:pasted"),
        ("ALL_PROXY", "ftp://pasted@proxy.test"),
        ("NO_PROXY", "proxy.test:pasted"),
        ("no_proxy", "proxy.test:pasted"),
        ("SSL_CERT_FILE", "/no/pasted.pem"),
        ("SSL_CERT_DIR", "/no/pasted"),
    ],
)
def test_an_unusable_value_is_refused_by_name_only(
    config: GatewayConfig, environ: dict[str, str], monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(GatewayConfigError, match=f"^{name} ") as raised:
        gateway_pool(config, environ)

    assert "pasted" not in "".join(traceback.format_exception(raised.value))
    assert raised.value.__context__ is None  # an error reporter reads the client's own error from here
    assert raised.value.__cause__ is None


@pytest.mark.parametrize(
    "variables",
    [
        {"HTTPS_PROXY": "user:word@proxy.test:3128", "NO_PROXY": "corp.test"},
        {"HTTPS_PROXY": "ftp://proxy.test", "https_proxy": "http://proxy.test:3128"},
        {"HTTPS_PROXY": "ftp://proxy.test", "NO_PROXY": "*"},
        {"SSL_CERT_DIR": "/no/such/folder", "SSL_CERT_FILE": certifi.where()},
        {"SSL_CERT_DIR": os.pathsep.join(["/no/such/folder", str(Path(certifi.where()).parent), "/no/other"])},
    ],
    ids=["no scheme", "lower case wins", "every host bypassed", "CA file wins", "one CA folder of a list exists"],
)
def test_a_setup_the_clients_accept_is_accepted(
    config: GatewayConfig, environ: dict[str, str], monkeypatch: pytest.MonkeyPatch, variables: dict[str, str]
) -> None:
    for name, value in variables.items():
        monkeypatch.setenv(name, value)

    gateway_pool(config, environ)


@pytest.mark.parametrize(
    "proxies",
    [
        {"HTTPS_PROXY": "user:word@proxy.test:3128"},
        {"HTTPS_PROXY": "ftp://proxy.test", "https_proxy": "http://proxy.test:3128"},
    ],
    ids=["no scheme", "overridden"],
)
def test_a_proxy_the_clients_accept_is_not_blamed_for_a_bad_bypass(
    config: GatewayConfig, environ: dict[str, str], monkeypatch: pytest.MonkeyPatch, proxies: dict[str, str]
) -> None:
    for name, value in proxies.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("NO_PROXY", "proxy.test:pasted")

    with pytest.raises(GatewayConfigError, match=r"^NO_PROXY "):
        gateway_pool(config, environ)
