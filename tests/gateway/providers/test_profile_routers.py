"""A pooled router on a routing profile: a decider is asked only when allowed, with the profile's current key.

The decider is the reference router service on a loopback port, which records every request it answers and turns
away one that lacks its bearer key; the vendors are the fake one.
"""

from __future__ import annotations

import socket
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tests.fixtures.fake_provider import FakeVendor
from tests.gateway.providers.conftest import gateway_config
from tests.gateway.providers.test_factory import SpyCloser
from tests.gateway.providers.test_routers import KEYED
from tests.routing_remote_helpers import KEY, Recorder, running
from web_router.routing.contract import RouteDecision, RouteRequest
from web_router.routing.registry import register_router, unregister_router
from web_router_gateway.config import GatewayConfig
from web_router_gateway.providers import CredentialError, Route, gateway_pool

RANKED = Route("main", profile="ranked")
SECRET = "env:GW_ROUTER_KEY"
LOOPBACK = "127.0.0.1"


@pytest.fixture
def offline(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    """Every connect and lookup made, each refused but those to the loopback decider."""
    made: list[object] = []
    connect, lookup = socket.socket.connect, socket.getaddrinfo

    def checked(real: Any, host: Any) -> Any:
        def call(*args: Any, **kwargs: Any) -> Any:
            made.append(args)
            if host(args) != LOOPBACK:
                raise AssertionError(f"a test tried the network: {args!r}")
            return real(*args, **kwargs)

        return call

    monkeypatch.setattr(socket.socket, "connect", checked(connect, lambda args: args[1][0]))
    monkeypatch.setattr(socket, "getaddrinfo", checked(lookup, lambda args: args[0]))
    return made


@pytest.fixture
def fake() -> Iterator[FakeVendor]:
    vendor = FakeVendor(KEYED)
    with vendor.installed("tavily", "exa", methods=["search"]):
        yield vendor


@pytest.fixture
def decider() -> Iterator[tuple[Any, Recorder]]:
    recorder = Recorder()
    with running(recorder) as server:
        yield server, recorder


def _config(tmp_path: Path, router: dict[str, Any], *, external: bool) -> GatewayConfig:
    profile = {"id": "ranked", **router}
    return gateway_config(tmp_path, routing={"profiles": [profile], "external_routers": external})


def _remote(server: Any) -> dict[str, Any]:
    return {"router": "remote", "options": {"url": server.url, "decision_cost_usd": 0}, "secret": SECRET}


async def _search(config: GatewayConfig, environ: dict[str, str], provider: str = "auto") -> str:
    async with gateway_pool(config, environ, SpyCloser()).lease_async(RANKED) as router:
        return (await router.search("q", provider=provider)).provider


@pytest.mark.parametrize(
    "router",
    [
        lambda server: _remote(server),
        lambda server: {
            "router": "fallback",
            "options": {"routers": ["rules", {"name": "remote", "url": server.url}]},
            "secret": SECRET,
        },
    ],
)
async def test_with_the_switch_off_no_decider_is_sent_anything(
    tmp_path: Path,
    environ: dict[str, str],
    decider: tuple[Any, Recorder],
    router: Any,
    fake: FakeVendor,
    offline: list[object],
) -> None:
    server, recorder = decider
    with pytest.raises(CredentialError, match="external_routers off"):
        await _search(_config(tmp_path, router(server), external=False), {**environ, "GW_ROUTER_KEY": KEY})

    assert recorder.bodies == []
    assert offline == []
    assert not fake.ledger.calls


async def test_a_granted_decider_is_asked_with_the_profiles_key(
    tmp_path: Path, environ: dict[str, str], decider: tuple[Any, Recorder], fake: FakeVendor
) -> None:
    server, recorder = decider
    config = _config(tmp_path, _remote(server), external=True)

    routed = await _search(config, {**environ, "GW_ROUTER_KEY": KEY})
    assert routed in {"tavily", "exa"}
    assert len(recorder.bodies) == 1
    assert await _search(config, {**environ, "GW_ROUTER_KEY": KEY}, provider="tavily") == "tavily"
    assert len(recorder.bodies) == 1  # a call that names its provider is not routed
    booked = [(call.provider, call.alias) for call in fake.ledger.calls]
    assert booked == [(routed, f"{routed}@main"), ("tavily", "tavily@main")]  # each vendor got its own key alone


async def test_a_rotated_key_reaches_the_decider_on_a_new_router(
    tmp_path: Path, environ: dict[str, str], decider: tuple[Any, Recorder], fake: FakeVendor
) -> None:
    server, recorder = decider
    closer, secrets = SpyCloser(), {**environ, "GW_ROUTER_KEY": "test-old-router-key"}
    pool = gateway_pool(_config(tmp_path, _remote(server), external=True), secrets, closer)
    async with pool.lease_async(RANKED) as stale:  # a call still running when the key changes
        secrets["GW_ROUTER_KEY"] = KEY
        async with pool.lease_async(RANKED) as fresh:
            await fresh.search("q")
        assert len(recorder.bodies) == 1
        assert closer.closed == []  # not closed under the running call
        await stale.search("q")
        assert len(recorder.bodies) == 1  # it finished on the old key, which the service turned away

    assert fresh is not stale
    assert closer.closed == [stale]


async def test_a_missing_decider_key_fails_the_lease_closed(
    tmp_path: Path, environ: dict[str, str], decider: tuple[Any, Recorder], fake: FakeVendor
) -> None:
    server, recorder = decider
    unset = {name: value for name, value in environ.items() if name != "GW_ROUTER_KEY"}
    with pytest.raises(CredentialError, match="cannot be read"):
        await _search(_config(tmp_path, _remote(server), external=True), unset)

    assert recorder.bodies == []
    assert not fake.ledger.calls


async def test_a_local_router_plans_without_the_network(
    tmp_path: Path, environ: dict[str, str], fake: FakeVendor, offline: list[object]
) -> None:
    config = _config(tmp_path, {"router": "preferred", "options": {"prefer": "cheap"}}, external=False)

    assert await _search(config, environ) in {"tavily", "exa"}
    assert offline == []


class _Plugin:
    """A plugin router that uses up its options as it is built, and ranks exa first for a search."""

    def __init__(self, *, settings: dict[str, Any], seen: list[str]) -> None:
        self.route_tools, self.seen = settings.pop("methods", []), seen
        seen.append("built")

    def route(self, request: RouteRequest) -> RouteDecision:
        self.seen.append("asked")
        return RouteDecision(providers={"search": ["exa"]})

    def close(self) -> None:
        self.seen.append("closed")


async def test_a_fallbacks_plugin_is_built_once_to_check_it_and_still_routes(
    tmp_path: Path, environ: dict[str, str], fake: FakeVendor
) -> None:
    seen: list[str] = []
    register_router("acme-once", lambda settings: _Plugin(settings=settings, seen=seen))
    member = {"name": "acme-once", "settings": {"methods": ["search"]}, "decision_cost_usd": 0}
    try:
        options = {"routers": [member], "route_tools": ["search"]}
        config = _config(tmp_path, {"router": "fallback", "options": options}, external=True)
        assert seen == ["built", "closed"]

        assert await _search(config, environ) == "exa"
        assert seen.count("asked") == 1
        assert await _search(config, environ, provider="tavily") == "tavily"
        assert seen.count("asked") == 1  # a call that names its provider is not routed
    finally:
        unregister_router("acme-once")
