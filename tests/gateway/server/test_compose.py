"""The single-VM Compose deployment keeps its promises without Docker: deploy/compose/smoke.sh runs them live."""

from __future__ import annotations

import ipaddress
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from web_router_gateway.config import load_config
from web_router_gateway.constants import ENV_CONFIG, ENV_FIELDS, ENV_PREFIX, ENV_SECRETS
from web_router_gateway.server.bind import check_binds

COMPOSE_DIR = Path(__file__).resolve().parents[3] / "deploy" / "compose"
DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")


@pytest.fixture(scope="module")
def compose() -> dict[str, Any]:
    document: dict[str, Any] = yaml.safe_load((COMPOSE_DIR / "compose.yaml").read_text())
    return document


@pytest.fixture(scope="module")
def gateway_yaml() -> dict[str, Any]:
    document: dict[str, Any] = yaml.safe_load((COMPOSE_DIR / "gateway.yaml").read_text())
    return document


def test_only_caddy_publishes_ports(compose: dict[str, Any]) -> None:
    published = {name for name, service in compose["services"].items() if service.get("ports")}
    assert published == {"caddy"}
    assert all(not service.get("expose") for service in compose["services"].values())


def test_the_gateway_trusts_caddy_alone(compose: dict[str, Any], gateway_yaml: dict[str, Any]) -> None:
    client_ip = gateway_yaml["server"]["client_ip"]
    caddy_address = ipaddress.ip_address(compose["services"]["caddy"]["networks"]["edge"]["ipv4_address"])
    assert client_ip["mode"] == "forwarded"
    assert [ipaddress.ip_network(proxy) for proxy in client_ip["trusted_proxies"]] == [
        ipaddress.ip_network(f"{caddy_address}/32")
    ]
    (pool,) = compose["networks"]["edge"]["ipam"]["config"]
    assert caddy_address in ipaddress.ip_network(pool["subnet"])
    assert caddy_address not in ipaddress.ip_network(pool["ip_range"]), "another container could take it"
    assert "header_up X-Forwarded-For {remote_host}" in (COMPOSE_DIR / "Caddyfile").read_text()


def test_the_configuration_starts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("WEB_ROUTER_GATEWAY_DATA_DIR", "WEB_ROUTER_GATEWAY_CONFIG"):
        monkeypatch.delenv(name, raising=False)
    config = load_config(COMPOSE_DIR / "gateway.yaml", environ={}).config
    check_binds(config)
    assert config.database.url == "file:/run/secrets/database_url"


def test_the_gateway_sets_only_variables_it_reads(compose: dict[str, Any]) -> None:
    known = {ENV_CONFIG, *ENV_FIELDS, *ENV_SECRETS}
    for name in ("gateway", "migrate"):
        names = {key for key in compose["services"][name]["environment"] if key.startswith(ENV_PREFIX)}
        assert names <= known, f"{name} sets variables the Gateway ignores: {sorted(names - known)}"


def test_the_database_has_no_way_out(compose: dict[str, Any]) -> None:
    assert compose["networks"]["db"] == {"internal": True}
    assert compose["services"]["postgres"]["networks"] == ["db"]
    assert "db" not in compose["services"]["caddy"]["networks"]


def test_secrets_are_mounted_files_never_environment(compose: dict[str, Any]) -> None:
    assert all(secret["file"].startswith("./secrets/") for secret in compose["secrets"].values())
    for service in compose["services"].values():
        for name, value in (service.get("environment") or {}).items():
            assert "PASSWORD" not in name or name.endswith("_FILE")
            assert "postgresql://" not in str(value)
    assert "secrets/" in (COMPOSE_DIR / ".gitignore").read_text().split()


def test_the_gateway_container_is_locked_down(compose: dict[str, Any]) -> None:
    gateway = compose["services"]["gateway"]
    assert gateway["read_only"] is True
    assert gateway["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in gateway["security_opt"]
    assert any(volume.endswith(":/etc/webrouter-gateway/gateway.yaml:ro") for volume in gateway["volumes"])


def test_every_image_is_pinned_by_digest(compose: dict[str, Any]) -> None:
    for name, service in compose["services"].items():
        if "build" not in service:
            assert DIGEST.search(service["image"]), name
