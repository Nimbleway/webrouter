"""``webrouter-gateway up`` as a process: both listeners, a clean stop and one owner per database."""

from __future__ import annotations

import base64
import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest

STARTUP_SECONDS = 20
MASTER_KEY = base64.b64encode(b"k" * 32).decode()
"""A well-formed master key, made up for these tests."""


def _free_ports() -> tuple[int, int]:
    """Two ports held at once, so they differ: a probe closed before the next one binds can hand out its port again."""
    with socket.socket() as data, socket.socket() as admin:
        data.bind(("127.0.0.1", 0))
        admin.bind(("127.0.0.1", 0))
        return data.getsockname()[1], admin.getsockname()[1]


def _env(data_dir: Path, **extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("WEB_ROUTER_GATEWAY_")}
    env["WEB_ROUTER_GATEWAY_DATA_DIR"] = str(data_dir)
    env["WEB_ROUTER_GATEWAY_MASTER_KEY"] = MASTER_KEY
    data_port, admin_port = _free_ports()
    env["WEB_ROUTER_GATEWAY_PORT"] = str(data_port)
    env["WEB_ROUTER_GATEWAY_ADMIN_PORT"] = str(admin_port)
    return {**env, **extra}


def _start(env: dict[str, str], module: str = "web_router_gateway") -> subprocess.Popen[str]:
    """Start ``up`` in a process of its own, from ``module``'s command line."""
    command = [sys.executable, "-m", module, "up"]
    return subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def _wait_ready(env: dict[str, str], process: subprocess.Popen[str]) -> None:
    url = f"http://127.0.0.1:{env['WEB_ROUTER_GATEWAY_PORT']}/"
    deadline = time.monotonic() + STARTUP_SECONDS
    while time.monotonic() < deadline:
        assert process.poll() is None, process.communicate()
        try:
            httpx.get(url)
            return
        except httpx.TransportError:
            pass
        time.sleep(0.1)
    raise AssertionError("up never started listening")


@contextmanager
def running_up(data_dir: Path, **extra: str) -> Iterator[tuple[dict[str, str], subprocess.Popen[str]]]:
    env = _env(data_dir, **extra)
    process = _start(env)
    try:
        _wait_ready(env, process)
        yield env, process
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()


@pytest.fixture
def running(tmp_path: Path) -> Iterator[tuple[dict[str, str], subprocess.Popen[str]]]:
    with running_up(tmp_path / "data") as up:
        yield up


def test_both_listeners_answer_on_their_own_ports(running: tuple[dict[str, str], subprocess.Popen[str]]) -> None:
    env, _ = running
    data = httpx.get(f"http://127.0.0.1:{env['WEB_ROUTER_GATEWAY_PORT']}/")
    assert data.status_code == 401, "the REST API wants a key"
    usage = f"http://127.0.0.1:{env['WEB_ROUTER_GATEWAY_ADMIN_PORT']}/admin/v1/keys/ci-bot/usage"
    assert httpx.get(usage).status_code == 401, "the admin API wants an admin key"


def test_both_listeners_answer_the_probes_and_only_admin_has_metrics(
    running: tuple[dict[str, str], subprocess.Popen[str]],
) -> None:
    env, _ = running
    for port in (env["WEB_ROUTER_GATEWAY_PORT"], env["WEB_ROUTER_GATEWAY_ADMIN_PORT"]):
        assert httpx.get(f"http://127.0.0.1:{port}/healthz").json() == {"status": "ok"}
        assert httpx.get(f"http://127.0.0.1:{port}/readyz").json() == {"status": "ready"}
    data_metrics = httpx.get(f"http://127.0.0.1:{env['WEB_ROUTER_GATEWAY_PORT']}/metrics")
    assert data_metrics.status_code == 401 and "# TYPE" not in data_metrics.text
    reply = httpx.get(f"http://127.0.0.1:{env['WEB_ROUTER_GATEWAY_ADMIN_PORT']}/metrics")
    assert reply.json()["error"]["code"] == "not_found", "no scrape token is configured"


def test_with_a_scrape_token_only_the_admin_listener_serves_metrics(tmp_path: Path) -> None:
    (config := tmp_path / "gateway.yaml").write_text("telemetry:\n  scrape_tokens: ['env:SCRAPE_TOKEN']\n")
    bearer = {"Authorization": "Bearer scrape-token"}
    with running_up(tmp_path / "data", WEB_ROUTER_GATEWAY_CONFIG=str(config), SCRAPE_TOKEN="scrape-token") as (env, _):
        data = httpx.get(f"http://127.0.0.1:{env['WEB_ROUTER_GATEWAY_PORT']}/metrics", headers=bearer)
        assert data.status_code == 401  # a scrape token is no data key, and the data listener has no /metrics
        admin = httpx.get(f"http://127.0.0.1:{env['WEB_ROUTER_GATEWAY_ADMIN_PORT']}/metrics", headers=bearer)
        assert admin.status_code == 200
        assert 'webrouter_gateway_phase{phase="ready"} 1' in admin.text


def test_the_admin_listener_serves_the_admin_api_with_the_files_time_zone_and_teams(tmp_path: Path) -> None:
    (config := tmp_path / "gateway.yaml").write_text("budgets: { timezone: Asia/Tokyo }\nteams: [{ id: ml }]\n")
    env = _env(tmp_path / "data", WEB_ROUTER_GATEWAY_CONFIG=str(config))
    gateway = [sys.executable, "-m", "web_router_gateway"]
    subprocess.run([*gateway, "migrate"], env=env, capture_output=True, check=True)
    minted = subprocess.run([*gateway, "admin", "bootstrap"], env=env, capture_output=True, text=True, check=True)
    process = _start(env)
    try:
        _wait_ready(env, process)
        keys = f"http://127.0.0.1:{env['WEB_ROUTER_GATEWAY_ADMIN_PORT']}/admin/v1/keys"
        body = {"name": "ci-bot", "team": "ml", "budgets": [{"period": "day", "limit_usd": 5}]}
        created = httpx.post(keys, json=body, headers={"Authorization": f"Bearer {minted.stdout.strip()}"})
        assert created.status_code == 201, created.text
        assert created.json()["budgets"][0]["period_start"].endswith("T00:00:00+09:00")
    finally:
        process.kill()
        process.communicate()


def test_sigterm_stops_both_listeners_cleanly(running: tuple[dict[str, str], subprocess.Popen[str]]) -> None:
    env, process = running
    process.send_signal(signal.SIGTERM)
    out, err = process.communicate(timeout=STARTUP_SECONDS)
    assert process.returncode == 0, err
    assert "serving data on 127.0.0.1:" in out
    with pytest.raises(httpx.TransportError):
        httpx.get(f"http://127.0.0.1:{env['WEB_ROUTER_GATEWAY_ADMIN_PORT']}/")


def test_a_second_process_cannot_own_the_same_database(
    running: tuple[dict[str, str], subprocess.Popen[str]],
) -> None:
    env, _ = running
    second = _start(_env(Path(env["WEB_ROUTER_GATEWAY_DATA_DIR"])))
    _, err = second.communicate(timeout=STARTUP_SECONDS)
    assert second.returncode == 1
    assert "SQLite" in err


def test_the_store_survives_a_restart(tmp_path: Path) -> None:
    env = _env(tmp_path / "data")
    for _ in range(2):
        process = _start(env)
        _wait_ready(env, process)
        process.send_signal(signal.SIGTERM)
        assert process.wait(timeout=STARTUP_SECONDS) == 0
    assert (tmp_path / "data" / "gateway.sqlite3").is_file()


def test_a_public_bind_is_refused_before_the_store_is_touched(tmp_path: Path) -> None:
    env = _env(tmp_path / "data", WEB_ROUTER_GATEWAY_HOST="0.0.0.0")
    process = _start(env)
    _, err = process.communicate(timeout=STARTUP_SECONDS)
    assert process.returncode == 2
    assert "server.data binds 0.0.0.0" in err
    assert not (tmp_path / "data").exists()


def test_an_unreachable_postgres_is_refused(tmp_path: Path) -> None:
    """``up`` migrates SQLite only; a PostgreSQL URL it cannot reach fails as a store error, not a crash."""
    env = _env(tmp_path / "data", WEB_ROUTER_GATEWAY_DATABASE_URL="postgresql://gw@127.0.0.1:1/none")
    process = _start(env)
    _, err = process.communicate(timeout=STARTUP_SECONDS)
    assert process.returncode == 1
    assert err.startswith("webrouter-gateway: cannot use the postgresql database"), err
    assert "Traceback" not in err


def test_a_taken_port_stops_up_before_anything_serves(tmp_path: Path) -> None:
    env = _env(tmp_path / "data")
    with socket.socket() as squatter:
        squatter.bind(("127.0.0.1", int(env["WEB_ROUTER_GATEWAY_ADMIN_PORT"])))
        squatter.listen()
        process = _start(env)
        out, err = process.communicate(timeout=STARTUP_SECONDS)
    assert process.returncode == 1, err
    assert err.startswith("webrouter-gateway: cannot listen for server.admin on 127.0.0.1:"), err
    assert "serving" not in out
    assert "Traceback" not in err


def test_an_unusable_proxy_stops_up_before_anything_serves(tmp_path: Path) -> None:
    env = _env(tmp_path / "data", HTTPS_PROXY="http://user:test-proxy-password@127.0.0.1:not-a-port")
    env.pop("https_proxy", None)  # the lower-case form would win
    process = _start(env)
    out, err = process.communicate(timeout=STARTUP_SECONDS)
    assert process.returncode == 2, err
    assert err.startswith("webrouter-gateway: ") and "HTTPS_PROXY" in err
    assert "test-proxy-password" not in err and "Traceback" not in err
    assert "serving" not in out
