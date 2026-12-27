"""The Cloud Run example agrees with the Gateway it runs. `tofu test`, run by hand, checks the HCL itself."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from web_router_gateway.config import load_config
from web_router_gateway.constants import ENV_CONFIG, ENV_FIELDS, ENV_PREFIX, ENV_SECRETS
from web_router_gateway.middleware.client_ip import ClientIpResolver
from web_router_gateway.server.bind import check_binds
from web_router_gateway.storage.url import database_url

EXAMPLE_DIR = Path(__file__).resolve().parents[3] / "deploy" / "terraform" / "examples" / "google-cloud-run"
SERVICE = (EXAMPLE_DIR / "service.tf").read_text()


def test_the_configuration_starts_with_the_services_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (ENV_CONFIG, f"{ENV_PREFIX}DATA_DIR"):
        monkeypatch.delenv(name, raising=False)
    (template,) = re.findall(r'format\("(postgresql://[^"]+)"', (EXAMPLE_DIR / "database.tf").read_text())
    environ = {f"{ENV_PREFIX}DATABASE_URL": template % ("x", "project:region:name")}
    config = load_config(EXAMPLE_DIR / "gateway.yaml", environ=environ).config
    check_binds(config)
    assert database_url(config, environ).query == {"unix_sock": "/cloudsql/project:region:name/.s.PGSQL.5432"}
    (timeout,) = re.findall(r'timeout\s+= "(\d+)s"', SERVICE)
    assert int(timeout) >= config.timeouts.call_seconds + config.limits.wait_seconds + 10
    assert config.server.data.host == "0.0.0.0"  # Cloud Run reaches the instance from outside its loopback
    assert f"container_port = {config.server.data.port}\n" in SERVICE
    # No caller can choose its own address: Cloud Run's peer address is not trusted, whatever the header says.
    resolver = ClientIpResolver(config.server.client_ip)
    assert resolver.resolve("169.254.1.1", [(b"x-forwarded-for", b"203.0.113.7")]).address is None


def test_the_service_sets_only_variables_the_gateway_reads() -> None:
    names = set(re.findall(rf"{ENV_PREFIX}[A-Z_]+", SERVICE))
    assert names == {f"{ENV_PREFIX}{name}" for name in ("CONFIG", "DATABASE_URL", "MASTER_KEY")}
    assert names <= {ENV_CONFIG, *ENV_FIELDS, *ENV_SECRETS}
