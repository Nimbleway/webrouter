"""The Cloud Run example agrees with the Gateway it runs. `tofu test`, run by hand, checks the HCL itself."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from web_router_gateway.config import load_config
from web_router_gateway.constants import ENV_CONFIG, ENV_FIELDS, ENV_PREFIX, ENV_SECRETS
from web_router_gateway.middleware.client_ip import ClientIpResolver
from web_router_gateway.observability.constants import HEALTH_PATH, READY_PATH
from web_router_gateway.server.bind import check_binds
from web_router_gateway.storage.url import database_url

EXAMPLE_DIR = Path(__file__).resolve().parents[3] / "deploy" / "terraform" / "examples" / "google-cloud-run"
SERVICE = (EXAMPLE_DIR / "service.tf").read_text()
DATABASE = (EXAMPLE_DIR / "database.tf").read_text()


def _only(pattern: str, text: str) -> str:
    (value,) = re.findall(pattern, text)
    return str(value)


def test_the_configuration_starts_with_the_services_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (ENV_CONFIG, f"{ENV_PREFIX}DATA_DIR"):
        monkeypatch.delenv(name, raising=False)
    template = _only(r'format\("(postgresql://[^"]+)"', DATABASE)
    environ = {f"{ENV_PREFIX}DATABASE_URL": template % ("x", "project:region:name")}
    config = load_config(EXAMPLE_DIR / "gateway.yaml", environ=environ).config
    check_binds(config)
    url = database_url(config, environ)
    assert _only(r'name\s+= "cloudsql"\s+mount_path = "([^"]+)"', SERVICE) == "/cloudsql"
    assert url.query == {"unix_sock": "/cloudsql/project:region:name/.s.PGSQL.5432"}
    assert url.username == _only(r'"google_sql_user" "this" {\s+name\s+= "([^"]+)"', DATABASE)
    assert url.database == _only(r'"google_sql_database" "this" {\s+name\s+= "([^"]+)"', DATABASE)
    longest_call = config.timeouts.call_seconds + config.limits.wait_seconds
    assert int(_only(r'timeout\s+= "(\d+)s"', SERVICE)) >= longest_call + 10
    assert config.server.data.host == "0.0.0.0"  # Cloud Run reaches the instance from outside its loopback
    assert f"container_port = {config.server.data.port}\n" in SERVICE
    # No caller can choose its own address: Cloud Run's peer address is not trusted, whatever the header says.
    resolver = ClientIpResolver(config.server.client_ip)
    assert resolver.resolve("169.254.1.1", [(b"x-forwarded-for", b"203.0.113.7")]).address is None


def test_the_container_starts_and_becomes_healthy() -> None:
    command = 'command = ["sh", "-c", "webrouter-gateway migrate && exec webrouter-gateway up"]\n'
    assert command in SERVICE
    assert not re.search(r"\bport\s+=", SERVICE)  # a probe with no port of its own uses the container's
    for probe, path in (("startup_probe", READY_PATH), ("liveness_probe", HEALTH_PATH)):
        assert _only(rf'{probe} {{[^"]*path = "([^"]+)"', SERVICE) == path
    folder = _only(r'name\s+= "config"\s+mount_path = "([^"]+)"', SERVICE)
    file = _only(r'items {\s+path\s+= "([^"]+)"', SERVICE)
    assert _only(rf'"{ENV_CONFIG}"\s+value = "([^"]+)"', SERVICE) == f"{folder}/{file}"
    assert f'secret_data = file("${{path.module}}/{file}")\n' in SERVICE
    mounted, volumes = (
        re.findall(rf'{block} {{\s+name\s+= "(\w+)"', SERVICE) for block in ("volume_mounts", "volumes")
    )
    assert mounted == volumes == ["config", "cloudsql"]
    # The socket's folder is named after the instance's connection name.
    assert "instances = [google_sql_database_instance.this.connection_name]\n" in SERVICE
    assert "secret_data, google_sql_database_instance.this.connection_name)\n" in DATABASE


def test_callers_reach_the_service_and_it_reaches_its_secrets_and_database() -> None:
    assert re.search(r"invoker_iam_disabled\s+= true\b", SERVICE)
    assert "ingress" not in SERVICE  # Cloud Run's default takes calls from the internet
    assert "service_account = google_service_account.this.email\n" in SERVICE
    roles = re.findall(r'role\s+= "roles/([^"]+)"\s+member\s+= google_service_account\.this\.member\n', SERVICE)
    assert roles == ["cloudsql.client", "secretmanager.secretAccessor"]


def test_the_readme_sets_the_vendor_variables_the_configuration_reads() -> None:
    read = re.findall(r"env:([A-Z_]+)", (EXAMPLE_DIR / "gateway.yaml").read_text())
    assert read == re.findall(r"vendor_secrets = { (\w+) =", (EXAMPLE_DIR / "README.md").read_text())


def test_the_service_sets_only_variables_the_gateway_reads() -> None:
    names = set(re.findall(rf"{ENV_PREFIX}[A-Z_]+", SERVICE))
    assert names == {f"{ENV_PREFIX}{name}" for name in ("CONFIG", "DATABASE_URL", "MASTER_KEY")}
    assert names <= {ENV_CONFIG, *ENV_FIELDS, *ENV_SECRETS}
