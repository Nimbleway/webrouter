"""The AWS ECS example agrees with the Gateway it runs. `tofu test`, run by hand, checks the HCL itself."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from web_router_gateway.config import load_config
from web_router_gateway.constants import ENV_CONFIG, ENV_FIELDS, ENV_PREFIX, ENV_SECRETS
from web_router_gateway.middleware.client_ip import ClientIpResolver
from web_router_gateway.observability.constants import READY_PATH
from web_router_gateway.server.bind import check_binds
from web_router_gateway.server.constants import CUT_OFF_SETTLE_SECONDS, GRACEFUL_SHUTDOWN_SECONDS, KEEP_ALIVE_SECONDS
from web_router_gateway.storage.url import database_url

AWS_DIR = Path(__file__).resolve().parents[3] / "deploy" / "terraform" / "examples" / "aws-ecs"
SERVICE = (AWS_DIR / "service.tf").read_text()
NETWORK = (AWS_DIR / "network.tf").read_text()
DATABASE = (AWS_DIR / "database.tf").read_text()


def _only(pattern: str, text: str) -> str:
    (value,) = re.findall(pattern, text)
    return str(value)


def _number(pattern: str, text: str) -> int:
    return int(_only(pattern, text))


def _task_env() -> dict[str, str]:
    """What the .tf files set on the task, with sample values for the ones AWS fills in."""
    return {
        f"{ENV_PREFIX}CLIENT_IP_MODE": _only(rf'"{ENV_PREFIX}CLIENT_IP_MODE", value = "(\w+)"', SERVICE),
        f"{ENV_PREFIX}TRUSTED_PROXIES": "10.0.0.0/24,10.0.1.0/24",
        f"{ENV_PREFIX}DATABASE_URL": _only(r'format\("(postgresql://[^"]+)"', DATABASE) % ("x", "db.example:5432"),
    }


def test_the_configuration_starts_with_the_tasks_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (ENV_CONFIG, f"{ENV_PREFIX}DATA_DIR"):
        monkeypatch.delenv(name, raising=False)
    environ = _task_env()
    config = load_config(AWS_DIR / "gateway.yaml", environ=environ).config
    check_binds(config)
    assert config.server.data.host == "0.0.0.0"  # the load balancer reaches the task from outside its loopback
    # Behind the load balancer, a caller is the address it adds to the header, not the load balancer's own.
    caller = ClientIpResolver(config.server.client_ip).resolve("10.0.1.7", [(b"x-forwarded-for", b"203.0.113.7")])
    assert str(caller.address) == "203.0.113.7"
    url = database_url(config, environ)
    assert url.username == _only(r'username\s+= "(\w+)"', DATABASE)
    assert url.database == _only(r'db_name\s+= "(\w+)"', DATABASE)
    assert url.query == {"sslmode": "verify-full"}
    longest_call = config.timeouts.call_seconds + config.limits.wait_seconds
    assert longest_call < _number(r"longest_call_seconds = (\d+)", NETWORK) < KEEP_ALIVE_SECONDS
    assert re.search(r"idle_timeout\s+= local\.longest_call_seconds\n", NETWORK)


def test_the_load_balancer_reaches_the_gateway() -> None:
    data = load_config(AWS_DIR / "gateway.yaml", environ=_task_env()).config.server.data
    ports = [int(port) for port in re.findall(r"port\s+= (\d+)", NETWORK + SERVICE, re.IGNORECASE)]
    # Every other port is HTTPS, PostgreSQL or "any": the rest lead to the data listener.
    assert {port for port in ports if port not in (0, 443, 5432)} == {data.port}
    assert _only(r'\bpath\s+= "([^"]+)"', NETWORK) == READY_PATH


def test_the_task_sets_only_variables_the_gateway_reads() -> None:
    names = set(re.findall(rf"{ENV_PREFIX}[A-Z_]+", SERVICE))
    assert names == {*_task_env(), f"{ENV_PREFIX}MASTER_KEY"}
    assert names <= {*ENV_FIELDS, *ENV_SECRETS}


def test_ecs_waits_for_the_gateway_to_stop() -> None:
    assert _number(r"stopTimeout\s+= (\d+)", SERVICE) > GRACEFUL_SHUTDOWN_SECONDS + CUT_OFF_SETTLE_SECONDS


def test_the_image_build_gets_only_what_the_dockerfile_copies() -> None:
    copied = re.findall(r"^COPY (?:--\S+ )*(\S+) \S+$", (AWS_DIR / "Dockerfile").read_text(), re.MULTILINE)
    lines = (AWS_DIR / ".dockerignore").read_text().splitlines()
    assert copied
    assert [line for line in lines if not line.startswith("#")] == ["*", *(f"!{name}" for name in copied)]


def test_the_image_leaves_the_configuration_open_to_the_gateway() -> None:
    dockerfile = (AWS_DIR / "Dockerfile").read_text()
    (path,) = re.findall(rf"{ENV_CONFIG}=(\S+)", dockerfile)
    # COPY gives a folder it makes the file's mode, which would shut the Gateway's user out: make the folder first.
    before, _, _ = dockerfile.partition(f"\nCOPY --chmod=0644 gateway.yaml {path}\n")
    assert before != dockerfile
    assert f"&& mkdir {Path(path).parent}\n" in before
