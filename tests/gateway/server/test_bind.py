"""A listener on anything but loopback starts only behind a named proxy, and never on the other's socket."""

from __future__ import annotations

from typing import Any

import pytest

from web_router_gateway.config import GatewayConfig
from web_router_gateway.errors import GatewayConfigError
from web_router_gateway.server.bind import check_binds, is_loopback

FORWARDED = {"mode": "forwarded", "trusted_proxies": ["172.31.240.2/32"]}


def _config(**server: Any) -> GatewayConfig:
    return GatewayConfig.model_validate({"server": server})


@pytest.mark.parametrize("host", ["127.0.0.1", "127.0.0.53", "::1", "localhost"])
def test_loopback_hosts(host: str) -> None:
    assert is_loopback(host)


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "10.0.0.5", "gateway", "localhost.example.com"])
def test_other_hosts_are_not_loopback(host: str) -> None:
    assert not is_loopback(host)


def test_the_defaults_start() -> None:
    check_binds(GatewayConfig())


@pytest.mark.parametrize("listener", ["data", "admin"])
def test_a_public_bind_in_direct_mode_is_refused(listener: str) -> None:
    config = _config(**{listener: {"host": "0.0.0.0"}})
    with pytest.raises(GatewayConfigError, match=f"server.{listener} binds 0.0.0.0"):
        check_binds(config)


def test_a_named_proxy_allows_a_public_bind() -> None:
    check_binds(_config(data={"host": "0.0.0.0"}, client_ip=FORWARDED))


def test_both_listeners_on_one_socket_are_refused() -> None:
    config = _config(admin={"host": "127.0.0.1", "port": 4000})
    with pytest.raises(GatewayConfigError, match=r"both bind 127\.0\.0\.1:4000"):
        check_binds(config)


def test_the_same_port_on_two_hosts_is_two_sockets() -> None:
    check_binds(_config(data={"host": "127.0.0.1", "port": 4000}, admin={"host": "::1", "port": 4000}))
