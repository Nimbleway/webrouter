"""Fixtures for the Gateway package tests: a gateway.yaml on disk and an empty environment."""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

import pytest

from web_router_gateway.config import load_config
from web_router_gateway.errors import GatewayConfigError

# A full gateway.yaml, as an operator would write it.
EXAMPLE = """
server:
  data:  { host: 0.0.0.0, port: 4000 }
  admin: { host: 127.0.0.1, port: 4001 }
  client_ip: { mode: direct, trusted_proxies: [] }
  public_url: https://webrouter.example.com
database:
  url: env:WEB_ROUTER_GATEWAY_DATABASE_URL
redis:
  url: env:WEB_ROUTER_GATEWAY_REDIS_URL
secrets:
  master_key: env:WEB_ROUTER_GATEWAY_MASTER_KEY
credentials:
  - { id: tavily-main, vendor: tavily, values: { api_key: env:TAVILY_API_KEY } }
  - { id: exa-main, vendor: exa, values: { api_key: env:EXA_API_KEY },
      budget: { limit_usd: 500, period: month } }
  - { id: nimble-bulk, vendor: nimble, values: { api_key: file:/run/secrets/nimble_bulk } }
credential_sets:
  - { id: default, members: [tavily-main, exa-main] }
  - { id: bulk, members: [nimble-bulk, tavily-main] }
lanes:
  - { id: live, sets: [{ set: default, weight: 1 }], max_concurrency: 32 }
  - { id: bulk, sets: [{ set: bulk, weight: 1 }], max_concurrency: 4, rpm: 120 }
routing:
  external_deciders: false
  default_profile: local
  profiles: [{ id: local, router: data-driven }]
policy:
  default:
    methods: [search, extract, answer, live_data, research]
    unpriced: deny
    max_cost_per_call_usd: 0.50
    domains: { deny: ["*.internal.example.com"], allow: [] }
    allow_private_networks: false
budgets:
  on_store_error: deny
  on_orphan: charge_estimate
  timezone: UTC
teams:
  - id: research
    lane: live
    budgets: [{ limit_usd: 200, period: month, alerts: [0.5, 0.8, 1.0] }]
privacy:
  store_queries: false
  store_urls: false
  event_retention_days: 90
  job_request_retention_hours: 24
telemetry:
  prometheus: true
  otlp_endpoint: null
"""


@pytest.fixture
def write_config(tmp_path: Path) -> Callable[[str], Path]:
    def write(text: str) -> Path:
        path = tmp_path / "gateway.yaml"
        path.write_text(text, encoding="utf-8")
        return path

    return write


@pytest.fixture(autouse=True)
def _no_gateway_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    """Variables from the shell running the tests must not leak into what a test loads."""
    for name in list(os.environ):
        if name.startswith("WEB_ROUTER_GATEWAY_"):
            monkeypatch.delenv(name)


WriteConfig = Callable[[str], Path]


def config_error(write_config: WriteConfig, text: str) -> str:
    """The message a file with ``text`` is refused with."""
    with pytest.raises(GatewayConfigError) as caught:
        load_config(write_config(text), environ={})
    return str(caught.value)
