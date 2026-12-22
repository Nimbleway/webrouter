"""``up`` signs each recorded request with the master key: a retry matches across a restart only under that key."""

from __future__ import annotations

import base64
import signal
from pathlib import Path

import pytest

from tests.gateway.server.conftest import Up, _launch, _search
from tests.gateway.server.test_up import MASTER_KEY, STARTUP_SECONDS, _wait_ready

VARIABLE = "WEB_ROUTER_GATEWAY_MASTER_KEY"
OTHER_KEY = base64.b64encode(b"o" * 32).decode()


@pytest.mark.parametrize(
    ("key", "status", "code"),
    [(MASTER_KEY, 409, "already_completed"), (OTHER_KEY, 503, "idempotency_store_unavailable")],
    ids=["same-key", "new-key"],
)
def test_a_retry_after_a_restart_is_matched_only_under_the_same_master_key(
    running: Up, tmp_path: Path, key: str, status: int, code: str
) -> None:
    assert _search(running.env, running.token, retry_key="once").status_code == 200
    running.process.send_signal(signal.SIGTERM)
    assert running.process.wait(timeout=STARTUP_SECONDS) == 0
    env = {**running.env, VARIABLE: key}
    restarted = _launch(env, tmp_path / "gateway.yaml")
    try:
        _wait_ready(env, restarted)
        reply = _search(env, running.token, retry_key="once")
    finally:
        restarted.kill()
        restarted.communicate()
    assert reply.status_code == status and reply.json()["error"]["code"] == code, reply.text
