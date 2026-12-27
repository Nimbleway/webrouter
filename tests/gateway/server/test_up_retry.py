"""``up`` signs each recorded request with the master key: a retry matches only while ``up`` holds that key."""

from __future__ import annotations

import base64
import signal
from pathlib import Path

import pytest

from tests.gateway.server.conftest import FAKE_UP, Up, _search
from tests.gateway.server.test_up import MASTER_KEY, STARTUP_SECONDS, _start, _wait_ready

VARIABLE = "WEB_ROUTER_GATEWAY_MASTER_KEY"
OTHER_KEY = base64.b64encode(b"o" * 32).decode()


@pytest.mark.parametrize(
    ("key", "previous", "status", "code"),
    [
        (MASTER_KEY, None, 409, "already_completed"),
        (OTHER_KEY, None, 503, "idempotency_store_unavailable"),
        (OTHER_KEY, MASTER_KEY, 409, "already_completed"),
    ],
    ids=["same-key", "new-key", "new-key-and-previous"],
)
def test_a_retry_after_a_restart_is_matched_only_while_its_master_key_is_held(
    serving: Up, key: str, previous: str | None, status: int, code: str
) -> None:
    assert _search(serving.env, serving.token, retry_key="once").status_code == 200
    serving.process.send_signal(signal.SIGTERM)
    assert serving.process.wait(timeout=STARTUP_SECONDS) == 0
    env = {**serving.env, VARIABLE: key}
    if previous is not None:
        env["GW_TEST_PREVIOUS"] = previous
        with Path(env["WEB_ROUTER_GATEWAY_CONFIG"]).open("a", encoding="utf-8") as config:
            config.write("secrets: { previous_master_key: env:GW_TEST_PREVIOUS }\n")
    restarted = _start(env, FAKE_UP)
    try:
        _wait_ready(env, restarted)
        reply = _search(env, serving.token, retry_key="once")
    finally:
        restarted.kill()
        restarted.communicate()
    assert reply.status_code == status and reply.json()["error"]["code"] == code, reply.text
