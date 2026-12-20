"""A pooled router holds its set's credentials only: no environment, keyless only when allowed, no local browser."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.fixtures.fake_provider import FakeVendor
from tests.fixtures.fake_provider.ledger import KEYLESS
from tests.gateway.providers.conftest import gateway_config
from web_router import AllProvidersFailedError, WebRouter
from web_router_gateway.config import GatewayConfig
from web_router_gateway.providers import CredentialError, CredentialResolver, PoolKey, ResolvedSet, Route
from web_router_gateway.providers.routers import build_router, check_key, keyed_chains, router_options

KEYED = {"test-tavily-1": "tavily@main", "test-exa-1": "exa@main", "test-exa-bulk": "exa@bulk"}


@pytest.fixture
def fake() -> Iterator[FakeVendor]:
    """The fake vendor standing in for Tavily and Exa, for search and extract, booking each key under its alias."""
    vendor = FakeVendor(KEYED)
    with vendor.installed("tavily", "exa", methods=["search", "extract"]):
        yield vendor


def _router(config: GatewayConfig, environ: dict[str, str], set_id: str) -> WebRouter:
    resolved = CredentialResolver(config, environ).resolve(set_id)
    return build_router(WebRouter, config, PoolKey(set_id), resolved)


def test_options_hold_the_set_and_read_no_environment(config: GatewayConfig, environ: dict[str, str]) -> None:
    options = router_options(CredentialResolver(config, environ).resolve("main"), keyless=False)

    assert options["use_environment"] is False
    assert options["url_policy"] == "public_only"
    assert options["data_api_credentials"]["datadog"] == {"api_key": "test-dd-api"}
    assert options["provider_config"]["tavily"] == {"api_key": "test-tavily-1"}
    assert options["provider_config"]["auto"]["chain"] == {
        "search": ["tavily", "exa"],
        "extract": ["tavily", "exa"],
        "browser": [],
    }


def test_keyless_allowed_leaves_search_and_extract_to_auto(config: GatewayConfig, environ: dict[str, str]) -> None:
    options = router_options(CredentialResolver(config, environ).resolve("main"), keyless=True)

    assert options["provider_config"]["auto"]["chain"] == {"browser": []}


def _holding(*names: str) -> ResolvedSet:
    return ResolvedSet("s", "f", {name: {"api_key": f"test-{name}"} for name in names}, {})


METHODS = ("search", "extract", "browser")


def test_a_keyed_chain_drops_every_keyless_member() -> None:
    assert keyed_chains(_holding(), METHODS) == {"search": [], "extract": [], "browser": []}
    assert keyed_chains(_holding("jina", "browserbase"), METHODS) == {
        "search": ["jina"],
        "extract": ["jina", "browserbase"],
        "browser": ["browserbase"],
    }


def test_a_keyed_chain_ignores_the_process_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BRAVE_API_KEY", "poison-brave")

    assert keyed_chains(_holding("exa"), ("search",)) == {"search": ["exa"]}


def test_calls_carry_the_sets_own_keys(
    fake: FakeVendor, config: GatewayConfig, environ: dict[str, str], offline: list[object]
) -> None:
    assert _router(config, environ, "main").search("q").provider == "tavily"
    assert _router(config, environ, "bulk").search("q").provider == "exa"

    assert [(row.provider, row.alias) for row in fake.ledger.calls] == [("tavily", "tavily@main"), ("exa", "exa@bulk")]
    assert offline == []


def test_a_set_without_a_backend_fails_closed(
    fake: FakeVendor, tmp_path: Path, environ: dict[str, str], offline: list[object]
) -> None:
    config = gateway_config(
        tmp_path,
        credentials=[{"id": "dd", "vendor": "datadog", "values": {"api_key": "env:GW_DATADOG_API"}}],
        credential_sets=[{"id": "apis", "members": ["dd"]}],
        lanes=[],
    )
    with pytest.raises(AllProvidersFailedError):
        _router(config, environ, "apis").search("q")
    assert not fake.ledger.calls
    assert offline == []


def test_an_allowed_keyless_tier_is_tried(
    fake: FakeVendor, tmp_path: Path, environ: dict[str, str], offline: list[object]
) -> None:
    config = gateway_config(
        tmp_path,
        keyless=True,
        credentials=[{"id": "dd", "vendor": "datadog", "values": {"api_key": "env:GW_DATADOG_API"}}],
        credential_sets=[{"id": "apis", "members": ["dd"]}],
        lanes=[],
    )
    with fake.installed("nimble", methods=["search"]):
        assert _router(config, environ, "apis").search("q").provider == "nimble"

    assert [(row.provider, row.alias) for row in fake.ledger.calls] == [("nimble", KEYLESS)]
    assert offline == []


@pytest.mark.parametrize(
    ("route", "refused"),
    [
        (Route("main", lane="nope"), "lane 'nope'"),
        (Route("main", preference="cheap"), "preference"),
        (Route("main", profile="nope"), "profile 'nope'"),
        (Route("main", profile="ranked"), "data-driven"),
    ],
)
def test_a_route_this_release_cannot_serve_is_refused(config: GatewayConfig, route: Route, refused: str) -> None:
    with pytest.raises(CredentialError, match=refused):
        check_key(config, route)


@pytest.mark.parametrize("route", [Route("main"), Route("main", lane="live", profile="plain")])
def test_auto_routes_pass(config: GatewayConfig, route: Route) -> None:
    check_key(config, route)
