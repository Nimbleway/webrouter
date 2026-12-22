"""``up`` as a real process over the fake vendor (:mod:`.fake_up`), with two virtual keys of team ``research``."""

from __future__ import annotations

import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import NamedTuple

import httpx
import pytest
from sqlalchemy import select

from tests.gateway.server.fake_up import CLOSED_VARIABLE, KEYS, SLOW_SECONDS, STARTED_VARIABLE
from tests.gateway.server.test_up import STARTUP_SECONDS, _env, _wait_ready
from web_router_gateway.api.constants import HEADER_IDEMPOTENCY_KEY
from web_router_gateway.auth import create_virtual_key
from web_router_gateway.config import GatewayConfig, load_config
from web_router_gateway.storage.models import budget_reservations
from web_router_gateway.storage.store import open_store

TEAM = "research"
ALLOWED_RANGE = "10.0.0.0/8"
GATEWAY_YAML = """\
credentials:
{credentials}
credential_sets: [{{ id: shared, members: [{members}] }}]
teams: [{{ id: {team} }}]
policy: {{ default: {{ unpriced: "flat:0.001" }} }}
"""


class Up(NamedTuple):
    env: dict[str, str]
    process: subprocess.Popen[str]
    token: str
    restricted: str
    """A key that accepts calls only from :data:`ALLOWED_RANGE`."""


def _config(tmp_path: Path) -> Path:
    lines = (f'  - {{ id: {n}, vendor: {n}, values: {{ api_key: "env:{_var(n)}" }} }}' for n in KEYS)
    text = GATEWAY_YAML.format(credentials="\n".join(lines), members=", ".join(KEYS), team=TEAM)
    path = tmp_path / "gateway.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def _var(backend: str) -> str:
    return "GW_TEST_KEY_" + backend.upper().replace("-", "_")


@pytest.fixture
def stop_env() -> dict[str, str]:
    """Variables that change how the process stops (see :mod:`.fake_up`)."""
    return {}


@pytest.fixture
def running(tmp_path: Path, stop_env: dict[str, str]) -> Iterator[Up]:
    path = _config(tmp_path)
    keys = {_var(n): k for n, k in KEYS.items()}
    noted = {STARTED_VARIABLE: str(tmp_path / "in-flight"), CLOSED_VARIABLE: str(tmp_path / "closed")}
    env = _env(tmp_path / "data", **keys, **stop_env, **noted)
    config = load_config(str(path)).config.model_copy(update={"data_dir": str(tmp_path / "data")})
    with open_store(config, migrate_schema=True) as store:
        token = create_virtual_key(store.engine, team=TEAM).token
        restricted = create_virtual_key(store.engine, team=TEAM, allowed_cidrs=(ALLOWED_RANGE,)).token
    process = _launch(env, path)
    try:
        _wait_ready(env, process)
        yield Up(env, process, token, restricted)
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()


def _launch(env: dict[str, str], path: Path) -> subprocess.Popen[str]:
    """Start ``up`` over the fake vendor in a process of its own, with ``path`` as its gateway.yaml."""
    command = [sys.executable, "-m", "tests.gateway.server.fake_up", "--config", str(path), "up"]
    return subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def _search(
    env: dict[str, str], token: str, query: str = "q", *, retry_key: str | None = None, **headers: str
) -> httpx.Response:
    url = f"http://127.0.0.1:{env['WEB_ROUTER_GATEWAY_PORT']}/v1/search"
    body = {"query": query, "provider": "vendor-a"}
    sent = {"Authorization": f"Bearer {token}", **headers}
    if retry_key is not None:
        sent[HEADER_IDEMPOTENCY_KEY] = retry_key
    return httpx.post(url, json=body, headers=sent, timeout=SLOW_SECONDS * 5)


def _wait_for(path: Path) -> None:
    deadline = time.monotonic() + STARTUP_SECONDS
    while not path.exists():
        assert time.monotonic() < deadline, "the call never got in flight"
        time.sleep(0.01)


def _try(call: Callable[[], httpx.Response]) -> httpx.Response | Exception:
    try:
        return call()
    except httpx.TransportError as error:
        return error


def _reservation_states(env: dict[str, str]) -> list[str]:
    config = GatewayConfig(data_dir=env["WEB_ROUTER_GATEWAY_DATA_DIR"])
    with open_store(config) as store, store.engine.connect() as connection:
        return [str(state) for state in connection.execute(select(budget_reservations.c.state)).scalars()]
