"""``up`` needs ``secrets.master_key``: it refuses to start without a well-formed one and never prints the key."""

from __future__ import annotations

import base64
from pathlib import Path

import pytest

from tests.gateway.server.test_up import STARTUP_SECONDS, _env, _start
from web_router_gateway.config import load_config
from web_router_gateway.errors import GatewayConfigError
from web_router_gateway.server.master_key import MSG_BAD_KEY, read_master_key

KEY = base64.b64encode(bytes(range(32))).decode()
VARIABLE = "WEB_ROUTER_GATEWAY_MASTER_KEY"
POSTGRES = {"WEB_ROUTER_GATEWAY_DATABASE_URL": "postgresql://gw@127.0.0.1:1/none"}


def test_a_well_formed_key_is_read_as_its_bytes() -> None:
    environ = {VARIABLE: KEY}
    assert read_master_key(load_config(environ=environ).config, environ) == bytes(range(32))


@pytest.mark.parametrize("value", ["not base64!", base64.b64encode(b"short").decode(), KEY + "AAAA"])
def test_a_malformed_key_is_refused_without_its_value(value: str) -> None:
    environ = {VARIABLE: value}
    with pytest.raises(GatewayConfigError) as refused:
        read_master_key(load_config(environ=environ).config, environ)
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
