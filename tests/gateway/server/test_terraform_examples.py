"""The AWS ECS example agrees with the Gateway it runs. `tofu test`, run by hand, checks the HCL itself."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from web_router_gateway.config import load_config
from web_router_gateway.constants import ENV_CONFIG, ENV_FIELDS, ENV_PREFIX, ENV_SECRETS
from web_router_gateway.server.bind import check_binds
from web_router_gateway.server.constants import CUT_OFF_SETTLE_SECONDS, GRACEFUL_SHUTDOWN_SECONDS, KEEP_ALIVE_SECONDS

AWS_DIR = Path(__file__).resolve().parents[3] / "deploy" / "terraform" / "examples" / "aws-ecs"
SERVICE = (AWS_DIR / "service.tf").read_text()
NETWORK = (AWS_DIR / "network.tf").read_text()
# What service.tf sets on the task, with one subnet's block for the load balancer's.
TASK_ENV = {
    f"{ENV_PREFIX}CLIENT_IP_MODE": "forwarded",
    f"{ENV_PREFIX}TRUSTED_PROXIES": "10.0.0.0/24,10.0.1.0/24",
    f"{ENV_PREFIX}DATABASE_URL": "postgresql://gateway:x@db.example:5432/gateway?sslmode=verify-full",
}


def _number(pattern: str, text: str) -> int:
    (value,) = re.findall(pattern, text)
    return int(value)


def test_the_configuration_starts_with_the_tasks_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (ENV_CONFIG, f"{ENV_PREFIX}DATA_DIR"):
        monkeypatch.delenv(name, raising=False)
    config = load_config(AWS_DIR / "gateway.yaml", environ=TASK_ENV).config
    check_binds(config)
    # The load balancer reaches the task from outside its loopback.
    assert (config.server.data.host, config.server.data.port) == ("0.0.0.0", _number(r"containerPort = (\d+)", SERVICE))
    assert "sslmode=verify-full" in (AWS_DIR / "database.tf").read_text()
    assert len(config.server.client_ip.trusted_proxies) == 2
    longest_call = config.timeouts.call_seconds + config.limits.wait_seconds
    assert longest_call < _number(r"longest_call_seconds = (\d+)", NETWORK) < KEEP_ALIVE_SECONDS
    assert re.search(r"idle_timeout\s+= local\.longest_call_seconds\n", NETWORK)


def test_the_task_sets_only_variables_the_gateway_reads() -> None:
    names = set(re.findall(rf"{ENV_PREFIX}[A-Z_]+", SERVICE))
    assert names == {*TASK_ENV, f"{ENV_PREFIX}MASTER_KEY"}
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
