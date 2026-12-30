"""Fixtures for the credential resolver and router pool: a gateway.yaml built in code and made-up secrets."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.fixtures.fake_provider.conftest import offline as offline
from web_router_gateway.config import GatewayConfig

SECRETS = {"GW_TAVILY": "test-tavily-1", "GW_EXA": "test-exa-1", "GW_DATADOG_API": "test-dd-api"}
"""The variables the configuration names, each holding a made-up key."""
SECRETS |= {"GW_ROUTER_KEY": "test-router-key"}
REMOTE_URL = "https://router.example.com/route"
"""A network decider's endpoint; nothing listens there, and tests capture every request to it."""
POISON = {"TAVILY_API_KEY": "poison-tavily", "EXA_API_KEY": "poison-exa", "DD_API_KEY": "poison-dd"}
"""Variables the library would read by itself; the Gateway must never send them."""


def gateway_config(tmp_path: Path, **overrides: Any) -> GatewayConfig:
    """Two sets: ``main`` (Tavily and Exa from env:, a Datadog data API key) and ``bulk`` (Exa from a file)."""
    secret = tmp_path / "exa_bulk"
    secret.write_text("test-exa-bulk\n")
    document: dict[str, Any] = {
        "credentials": [
            {"id": "tavily-main", "vendor": "tavily", "values": {"api_key": "env:GW_TAVILY"}},
            {"id": "exa-main", "vendor": "exa", "values": {"api_key": "env:GW_EXA"}},
            {"id": "exa-bulk", "vendor": "exa", "values": {"api_key": f"file:{secret}"}},
            {"id": "dd", "vendor": "datadog", "values": {"api_key": "env:GW_DATADOG_API"}},
        ],
        "credential_sets": [
            {"id": "main", "members": ["tavily-main", "exa-main", "dd"]},
            {"id": "bulk", "members": ["exa-bulk"]},
        ],
        "lanes": [{"id": "live", "sets": [{"set": "main"}]}],
        "routing": {
            "profiles": [
                {"id": "plain", "router": "preferred", "options": {"prefer": "cheap"}},
                {"id": "ranked", "router": "remote", "options": {"url": REMOTE_URL}, "secret": "env:GW_ROUTER_KEY"},
            ]
        },
    }
    document.update(overrides)
    return GatewayConfig.model_validate(document)


@pytest.fixture
def config(tmp_path: Path) -> GatewayConfig:
    return gateway_config(tmp_path)


@pytest.fixture
def environ() -> dict[str, str]:
    """The environment references are read from: the secrets, beside the library's own variables, poisoned."""
    return {**SECRETS, **POISON}


@pytest.fixture(autouse=True)
def poisoned(monkeypatch: pytest.MonkeyPatch) -> None:
    """The process environment holds keys of its own, which no Gateway router may pick up."""
    for name, value in POISON.items():
        monkeypatch.setenv(name, value)
