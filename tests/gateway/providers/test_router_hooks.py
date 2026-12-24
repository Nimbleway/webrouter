"""A pooled router runs no policy hooks, whatever hook settings the Gateway's own environment holds."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from tests.bay_helpers import bay_on
from tests.fixtures.fake_provider import FakeVendor
from web_router import WebRouter
from web_router.mcp.hooks_config import configured_hooks
from web_router_gateway.config import GatewayConfig
from web_router_gateway.providers import CredentialResolver
from web_router_gateway.providers.routers import build_router


@pytest.fixture
def fake() -> Iterator[FakeVendor]:
    vendor = FakeVendor({"test-tavily-1": "tavily@main"})
    with vendor.installed("tavily", methods=["search"]):
        yield vendor


@pytest.fixture
def bay_set(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Hook settings in the process environment, read afresh: ``configured_hooks`` keeps what it read."""
    bay_on(monkeypatch)
    configured_hooks.cache_clear()
    yield
    configured_hooks.cache_clear()


def test_hook_settings_in_the_environment_reach_no_pooled_router(
    fake: FakeVendor,
    config: GatewayConfig,
    environ: dict[str, str],
    offline: list[object],
    bay_set: None,
) -> None:
    assert configured_hooks()  # the settings are live: an MCP server here would run them

    router = build_router(WebRouter, config, CredentialResolver(config, environ).resolve("main"))
    response = router.search("q")

    assert router._hooks == () and response.provider == "tavily" and offline == []  # no call to the policy service
