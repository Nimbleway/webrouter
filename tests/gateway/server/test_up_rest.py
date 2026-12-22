"""``up`` serves the REST API on its data listener, as a real process over the fake vendor (:mod:`.fake_up`)."""

from __future__ import annotations

import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from tests.gateway.server.fake_up import BACKEND_TEXT, FAILED_URL, GRACE_VARIABLE, KEYS, SLOW, SLOW_SECONDS
from tests.gateway.server.test_up import STARTUP_SECONDS, _env, _wait_ready
from web_router_gateway.api.constants import MSG_FAILURE
from web_router_gateway.auth import create_virtual_key
from web_router_gateway.config import GatewayConfig, load_config
from web_router_gateway.storage.models import budget_reservations
from web_router_gateway.storage.store import open_store

TEAM = "research"
GATEWAY_YAML = """\
credentials:
{credentials}
credential_sets: [{{ id: shared, members: [{members}] }}]
teams: [{{ id: {team} }}]
policy: {{ default: {{ unpriced: "flat:0.001" }} }}
"""
Up = tuple[dict[str, str], subprocess.Popen[str], str]


def _config(tmp_path: Path) -> Path:
    lines = (f'  - {{ id: {n}, vendor: {n}, values: {{ api_key: "env:{_var(n)}" }} }}' for n in KEYS)
    text = GATEWAY_YAML.format(credentials="\n".join(lines), members=", ".join(KEYS), team=TEAM)
    path = tmp_path / "gateway.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def _var(backend: str) -> str:
    return "GW_TEST_KEY_" + backend.upper().replace("-", "_")


@pytest.fixture
def grace() -> str | None:
    """How long a stop waits for open calls, in seconds, when a test shortens it."""
    return None


@pytest.fixture
def running(tmp_path: Path, grace: str | None) -> Iterator[Up]:
    path = _config(tmp_path)
    env = _env(tmp_path / "data", **{_var(n): k for n, k in KEYS.items()})
    if grace is not None:
        env[GRACE_VARIABLE] = grace
    config = load_config(str(path)).config.model_copy(update={"data_dir": str(tmp_path / "data")})
    with open_store(config, migrate_schema=True) as store:
        token = create_virtual_key(store.engine, team=TEAM).token
    command = [sys.executable, "-m", "tests.gateway.server.fake_up", "--config", str(path), "up"]
    process = subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        _wait_ready(env, process)
        yield env, process, token
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()


def _search(env: dict[str, str], token: str, query: str = "q") -> httpx.Response:
    url = f"http://127.0.0.1:{env['WEB_ROUTER_GATEWAY_PORT']}/v1/search"
    body = {"query": query, "provider": "vendor-a"}
    return httpx.post(url, json=body, headers={"Authorization": f"Bearer {token}"}, timeout=SLOW_SECONDS * 5)


def test_a_virtual_key_searches_through_up(running: Up) -> None:
    env, _, token = running
    reply = _search(env, token)
    assert reply.status_code == 200, reply.text
    assert reply.json()["results"][0]["url"].startswith("https://vendor-a.")


def test_a_bad_key_is_refused_before_any_route(running: Up) -> None:
    env, _, token = running
    assert _search(env, token[:-2] + "xx").status_code == 401


@pytest.mark.parametrize("include_raw", [False, True], ids=["shaped", "raw"])
def test_a_failed_url_gives_the_caller_only_the_fixed_message(running: Up, include_raw: bool) -> None:
    env, _, token = running
    url = f"http://127.0.0.1:{env['WEB_ROUTER_GATEWAY_PORT']}/v1/extract"
    body = {"urls": ["https://docs.example/ok", FAILED_URL], "provider": "vendor-a", "include_raw": include_raw}
    reply = httpx.post(url, json=body, headers={"Authorization": f"Bearer {token}"}, timeout=STARTUP_SECONDS)
    assert reply.status_code == 200 and BACKEND_TEXT not in reply.text, reply.text
    sent = reply.json()
    assert "raw" not in sent and [d["url"] for d in sent["documents"]] == ["https://docs.example/ok"]
    assert [f["error"] for f in sent["failures"]] == [MSG_FAILURE.format(kind="upstream")]


@pytest.mark.parametrize("grace", [None, "0.3"], ids=["drained", "cut-off"])
def test_a_stop_during_a_call_settles_its_hold_before_the_process_exits(running: Up, grace: str | None) -> None:
    """A stop lets the call finish, or cancels it once the grace runs out; either way its hold is settled."""
    env, process, token = running
    replies: list[httpx.Response | Exception] = []
    call = threading.Thread(target=lambda: replies.append(_try(lambda: _search(env, token, SLOW))))
    call.start()
    time.sleep(SLOW_SECONDS / 4)
    process.send_signal(signal.SIGTERM)
    call.join(timeout=STARTUP_SECONDS)
    assert process.wait(timeout=STARTUP_SECONDS) == 0
    finished = isinstance(replies[0], httpx.Response) and replies[0].status_code == 200
    assert finished is (grace is None), replies
    assert _reservation_states(env) == ["settled"]


def _try(call: Callable[[], httpx.Response]) -> httpx.Response | Exception:
    try:
        return call()
    except httpx.TransportError as error:
        return error


def _reservation_states(env: dict[str, str]) -> list[str]:
    config = GatewayConfig(data_dir=env["WEB_ROUTER_GATEWAY_DATA_DIR"])
    with open_store(config) as store, store.engine.connect() as connection:
        return [str(state) for state in connection.execute(select(budget_reservations.c.state)).scalars()]
