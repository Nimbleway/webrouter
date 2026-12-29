"""``up`` needs ``secrets.master_key``: well formed, never printed, and the one that encrypted stored credentials."""

from __future__ import annotations

import base64
import subprocess
import sys
from pathlib import Path

import pytest

from tests.gateway.secrets.helpers import new_key
from tests.gateway.server.test_up import STARTUP_SECONDS, _env, _start, _wait_ready
from web_router_gateway.config import GatewayConfig, load_config
from web_router_gateway.errors import GatewayConfigError
from web_router_gateway.secrets.constants import MSG_BAD_KEY
from web_router_gateway.secrets.master_key import held, read
from web_router_gateway.server.data import request_digester

KEY = base64.b64encode(bytes(range(32))).decode()
VARIABLE = "WEB_ROUTER_GATEWAY_MASTER_KEY"


def test_a_well_formed_key_is_read_as_its_bytes() -> None:
    environ = {VARIABLE: KEY}
    assert read(load_config(environ=environ).config, environ) == bytes(range(32))


@pytest.mark.parametrize("value", ["not base64!", base64.b64encode(b"short").decode(), KEY + "AAAA"])
def test_a_malformed_key_is_refused_without_its_value(value: str) -> None:
    environ = {VARIABLE: value}
    with pytest.raises(GatewayConfigError) as refused:
        read(load_config(environ=environ).config, environ)
    assert str(refused.value) == MSG_BAD_KEY.format(setting="master_key") and value not in str(refused.value)


def test_a_malformed_previous_key_is_refused_by_its_own_name() -> None:
    secrets = {"master_key": "env:CURRENT", "previous_master_key": "env:PREVIOUS"}
    with pytest.raises(GatewayConfigError, match=r"^secrets\.previous_master_key must be 32 random bytes"):
        held(GatewayConfig.model_validate({"secrets": secrets}), {"CURRENT": KEY, "PREVIOUS": "bad-key"})


def test_a_request_signed_during_a_rotation_matches_under_the_new_key_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CURRENT", KEY)
    monkeypatch.setenv("PREVIOUS", new_key())
    current = {"master_key": "env:CURRENT"}
    both, alone = (
        request_digester(GatewayConfig.model_validate({"secrets": secrets}))
        for secrets in ({**current, "previous_master_key": "env:PREVIOUS"}, current)
    )
    assert alone.matches(both.sign("search", {"query": "a"}), "search", {"query": "a"})


@pytest.mark.parametrize(("value", "says"), [(None, "set secrets.master_key"), ("bad-key", "must be 32 random")])
def test_up_refuses_to_start_before_touching_the_store(tmp_path: Path, value: str | None, says: str) -> None:
    env = _env(tmp_path / "data")
    env.pop(VARIABLE)
    if value is not None:
        env[VARIABLE] = value
    process = _start(env)
    _, err = process.communicate(timeout=STARTUP_SECONDS)
    assert process.returncode == 2 and says in err and "openssl rand -base64 32" in err, err
    assert value is None or value not in err
    assert not (tmp_path / "data").exists()


def test_up_serves_stored_credentials_only_with_the_key_that_encrypted_them(tmp_path: Path) -> None:
    config = tmp_path / "gateway.yaml"
    config.write_text("credentials:\n  - { id: exa-main, vendor: exa, stored: true }\n")
    env = _env(tmp_path / "data", WEB_ROUTER_GATEWAY_CONFIG=str(config))
    key = {VARIABLE: new_key()}
    for command in (["migrate"], ["set-credential", "exa-main", "api_key"]):
        run = [sys.executable, "-m", "web_router_gateway", *command]
        subprocess.run(run, env={**env, **key}, input="test-exa-key\n", text=True, check=True, capture_output=True)

    process = _start({**env, VARIABLE: new_key()})
    out, err = process.communicate(timeout=STARTUP_SECONDS)
    assert process.returncode == 2 and "not the" in err and "Traceback" not in err, err
    assert "serving" not in out

    process = _start({**env, **key})
    try:
        _wait_ready(env, process)
    finally:
        process.kill()
        process.communicate()
