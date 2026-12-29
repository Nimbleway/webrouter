"""The single-VM Compose deployment keeps its promises without Docker: deploy/compose/smoke.sh runs them live."""

from __future__ import annotations

import ipaddress
import re
import shutil
import stat
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml
from starlette.applications import Starlette
from starlette.testclient import TestClient

from web_router_gateway.browser.constants import STOP_SECONDS as BROWSER_STOP_SECONDS
from web_router_gateway.config import load_config
from web_router_gateway.constants import ENV_CONFIG, ENV_FIELDS, ENV_PREFIX, ENV_SECRETS
from web_router_gateway.observability import with_probes
from web_router_gateway.observability.constants import READY_PATH
from web_router_gateway.observability.readiness import Readiness
from web_router_gateway.periodic import STOP_SECONDS as JOB_STOP_SECONDS
from web_router_gateway.server.bind import check_binds
from web_router_gateway.server.constants import CUT_OFF_SETTLE_SECONDS, GRACEFUL_SHUTDOWN_SECONDS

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


def test_the_healthcheck_asks_the_data_listener_if_it_is_ready(
    compose: dict[str, Any], gateway_yaml: dict[str, Any]
) -> None:
    probe = compose["services"]["gateway"]["healthcheck"]["test"][-1]
    data = gateway_yaml["server"]["data"]
    assert f"u.build_opener(u.ProxyHandler({{}})).open('http://{data['host']}:{data['port']}{READY_PATH}'" in probe


def test_the_data_listener_binds_the_edge_network_alone(compose: dict[str, Any], gateway_yaml: dict[str, Any]) -> None:
    networks = compose["services"]["gateway"]["networks"]
    assert networks == {"db": {}, "edge": {"aliases": [gateway_yaml["server"]["data"]["host"]]}}


def test_smoke_expects_the_body_readyz_sends() -> None:
    readiness = Readiness()
    readiness.mark_ready()
    with TestClient(with_probes(Starlette(), readiness)) as client:
        body = client.get(READY_PATH).text
    expected = re.search(r"^ready='(.*)'", (COMPOSE_DIR / "smoke.sh").read_text(), re.MULTILINE)
    assert expected is not None
    assert expected.group(1) == body


@pytest.mark.parametrize("script", ["smoke.sh", "browser-check.sh"])
def test_a_live_check_never_takes_its_project_or_images_from_the_caller(script: str) -> None:
    text = (COMPOSE_DIR / script).read_text()
    (files,) = re.findall(r"^export COMPOSE_FILE=(\S+)$", text, re.MULTILINE)
    variables = {
        name for file in files.split(":") for name in re.findall(r"\$\{(\w+)", (COMPOSE_DIR / file).read_text())
    }
    for name in {"COMPOSE_PROJECT_NAME"} | variables - {f"{ENV_PREFIX}MASTER_KEY"}:
        assert re.search(rf"^export {name}=[^$\s]+$", text, re.MULTILINE), f"{script} must pin {name}"
    assert not re.search(r"webrouter-[\w-]+:local", text)


def test_caddy_proxies_only_the_data_routes() -> None:
    caddyfile = (COMPOSE_DIR / "Caddyfile").read_text()
    paths = re.findall(r"^\s*@data path (.+)$", caddyfile, re.MULTILINE)
    assert paths == ["/v1 /v1/* /mcp /mcp/* /healthz /readyz"]
    # The matcher proxies, and every other path falls through to a 404.
    assert re.findall(r"^\s*(handle\b.*|respond .*)$", caddyfile, re.MULTILINE) == [
        "handle @data {",
        "handle {",
        "respond 404",
    ]


def test_the_gateway_sets_only_variables_it_reads(compose: dict[str, Any]) -> None:
    known = {ENV_CONFIG, *ENV_FIELDS, *ENV_SECRETS}
    for name in ("gateway", "migrate"):
        names = {key for key in compose["services"][name]["environment"] if key.startswith(ENV_PREFIX)}
        assert names <= known, f"{name} sets variables the Gateway ignores: {sorted(names - known)}"


def test_the_database_has_no_way_out(compose: dict[str, Any]) -> None:
    assert compose["networks"]["db"] == {"internal": True}
    assert compose["services"]["postgres"]["networks"] == ["db"]
    assert compose["services"]["migrate"]["networks"] == ["db"]
    assert "db" not in compose["services"]["caddy"]["networks"]


def test_the_master_key_comes_only_from_the_operator(compose: dict[str, Any]) -> None:
    variable = f"{ENV_PREFIX}MASTER_KEY"
    assert compose["services"]["gateway"]["environment"][variable].startswith(f"${{{variable}:?")
    assert variable not in compose["services"]["migrate"]["environment"]


def test_database_secrets_are_mounted_files(compose: dict[str, Any]) -> None:
    assert all(secret["file"].startswith("./secrets/") for secret in compose["secrets"].values())
    for service in compose["services"].values():
        for name, value in (service.get("environment") or {}).items():
            assert "PASSWORD" not in name or name.endswith("_FILE")
            assert "postgresql://" not in str(value)
    assert {"secrets/", "gateway.env", ".env", "*.dump"} <= set((COMPOSE_DIR / ".gitignore").read_text().split())


@pytest.mark.skipif(shutil.which("openssl") is None, reason="init-secrets.sh needs openssl")
def test_init_secrets_keeps_an_existing_password(tmp_path: Path) -> None:
    # The database volume was created with the first password: a second run must not replace it.
    script = shutil.copy(COMPOSE_DIR / "init-secrets.sh", tmp_path)
    secrets = tmp_path / "secrets"
    secrets.mkdir()
    secrets.chmod(0o755)  # an existing, looser folder: only the script's chmod makes it 0700
    subprocess.run(["bash", script], check=True, capture_output=True)
    first = (secrets / "postgres_password").read_text()
    subprocess.run(["bash", script], check=True, capture_output=True)
    url = (secrets / "database_url").read_text()
    assert (secrets / "postgres_password").read_text() == first
    assert url == f"postgresql://gateway:{first.strip()}@postgres:5432/gateway\n"
    # The folder keeps other host users out; the files stay readable to the containers' own users.
    modes = [stat.S_IMODE(path.stat().st_mode) for path in (secrets, *sorted(secrets.iterdir()))]
    assert modes == [0o700, 0o644, 0o644]


def test_the_gateway_container_is_locked_down(compose: dict[str, Any]) -> None:
    gateway = compose["services"]["gateway"]
    assert gateway["read_only"] is True
    assert gateway["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in gateway["security_opt"]
    assert gateway["tmpfs"] == ["/tmp"]
    assert gateway["depends_on"] == {"migrate": {"condition": "service_completed_successfully"}}
    assert gateway["restart"] == "unless-stopped"
    assert any(volume.endswith(":/etc/webrouter-gateway/gateway.yaml:ro") for volume in gateway["volumes"])


def test_compose_waits_for_the_gateway_to_stop(compose: dict[str, Any]) -> None:
    # Open requests get GRACEFUL_SHUTDOWN_SECONDS, then the calls cut off get CUT_OFF_SETTLE_SECONDS together,
    # then browser sessions get theirs, while a background job gets its own from the end of the first wait.
    grace = compose["services"]["gateway"].get("stop_grace_period", "")
    assert re.fullmatch(r"\d+s", grace), "set stop_grace_period in seconds"
    cut_off = CUT_OFF_SETTLE_SECONDS + BROWSER_STOP_SECONDS
    assert int(grace[:-1]) > GRACEFUL_SHUTDOWN_SECONDS + max(cut_off, JOB_STOP_SECONDS)


def test_migrate_alone_builds_and_every_other_image_is_pinned_by_digest(compose: dict[str, Any]) -> None:
    services = compose["services"]
    assert [name for name, service in services.items() if "build" in service] == ["migrate"]
    for name, service in services.items():
        if service["image"] != services["migrate"]["image"]:
            assert DIGEST.search(service["image"]), name
