"""The AWS ECS example agrees with the Gateway it runs. `tofu test`, run by hand, checks the HCL itself."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from web_router_gateway.config import load_config
from web_router_gateway.constants import ENV_CONFIG, ENV_FIELDS, ENV_PREFIX, ENV_SECRETS
from web_router_gateway.middleware.client_ip import ClientIpResolver
from web_router_gateway.observability.constants import READY_PATH
from web_router_gateway.periodic import STOP_SECONDS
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
    assert 'join(",", [for subnet in data.aws_subnet.public : subnet.cidr_block])' in SERVICE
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
    assert longest_call < int(_only(r"longest_call_seconds\s+= (\d+)", NETWORK)) < KEEP_ALIVE_SECONDS
    assert re.search(r"idle_timeout\s+= local\.longest_call_seconds\n", NETWORK)


def test_the_load_balancer_reaches_the_gateway() -> None:
    data = load_config(AWS_DIR / "gateway.yaml", environ=_task_env()).config.server.data
    port = str(data.port)
    # In the file's order: into and out of the load balancer, then into the Gateway, into PostgreSQL and out.
    rules = [("443", "443"), (port, port), (port, port), ("5432", "5432"), ("0", "0")]
    assert re.findall(r"from_port\s+= (\d+)\s+to_port\s+= (\d+)", NETWORK) == rules
    assert re.findall(r"^  port\s+= (\d+)", NETWORK, re.MULTILINE) == [port, "443"]  # the target group and the listener
    assert re.findall(r"(?:containerPort|container_port)\s+= (\d+)", SERVICE) == [port, port]
    assert _only(r'\bpath\s+= "([^"]+)"', NETWORK) == READY_PATH


def test_the_task_migrates_then_starts_with_its_secrets() -> None:
    assert re.findall(r'command\s+= \["(\w+)"\]', SERVICE) == ["migrate", "up"]
    assert re.findall(r"for name, arn in local\.(\w+)", SERVICE) == ["database_url", "secrets"]


def test_the_task_sets_only_variables_the_gateway_reads() -> None:
    names = set(re.findall(rf"{ENV_PREFIX}[A-Z_]+", SERVICE))
    assert names == {*_task_env(), f"{ENV_PREFIX}MASTER_KEY"}
    assert names <= {*ENV_FIELDS, *ENV_SECRETS}


def test_ecs_waits_for_the_gateway_to_stop() -> None:
    longest_stop = GRACEFUL_SHUTDOWN_SECONDS + max(CUT_OFF_SETTLE_SECONDS, STOP_SECONDS)
    assert int(_only(r"stopTimeout\s+= (\d+)", SERVICE)) > longest_stop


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
