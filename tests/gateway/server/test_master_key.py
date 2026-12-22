"""``up`` needs ``secrets.master_key``: well formed, never printed, and the one that encrypted stored credentials."""

from __future__ import annotations

import base64
import subprocess
import sys
from pathlib import Path

import pytest

from tests.gateway.secrets.helpers import new_key
from tests.gateway.server.test_up import STARTUP_SECONDS, _env, _start, _wait_ready
from web_router_gateway.config import load_config
from web_router_gateway.errors import GatewayConfigError
from web_router_gateway.secrets.constants import MSG_BAD_KEY
from web_router_gateway.secrets.master_key import read

KEY = base64.b64encode(bytes(range(32))).decode()
VARIABLE = "WEB_ROUTER_GATEWAY_MASTER_KEY"
POSTGRES = {"WEB_ROUTER_GATEWAY_DATABASE_URL": "postgresql://gw@127.0.0.1:1/none"}


def test_a_well_formed_key_is_read_as_its_bytes() -> None:
    environ = {VARIABLE: KEY}
    assert read(load_config(environ=environ).config, environ) == bytes(range(32))


@pytest.mark.parametrize("value", ["not base64!", base64.b64encode(b"short").decode(), KEY + "AAAA"])
def test_a_malformed_key_is_refused_without_its_value(value: str) -> None:
    environ = {VARIABLE: value}
    with pytest.raises(GatewayConfigError) as refused:
        read(load_config(environ=environ).config, environ)
    assert str(refused.value) == MSG_BAD_KEY and value not in str(refused.value)


@pytest.mark.parametrize("database", [{}, POSTGRES], ids=["sqlite", "postgresql"])
@pytest.mark.parametrize(("value", "says"), [(None, "set secrets.master_key"), ("bad-key", "must be 32 random")])
def test_up_refuses_to_start_before_touching_the_store(
    tmp_path: Path, database: dict[str, str], value: str | None, says: str
) -> None:
    env = _env(tmp_path / "data", **database)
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
