"""``up`` names each unset ``env:`` secret on stderr as it starts, and still becomes ready."""

from __future__ import annotations

import signal
from pathlib import Path

import httpx
import pytest

from tests.gateway.server.conftest import FAKE_UP, TEAM, _config, _search, _var
from tests.gateway.server.fake_up import KEYS
from tests.gateway.server.test_up import STARTUP_SECONDS, _env, _start, _wait_ready
from web_router_gateway.auth import create_virtual_key
from web_router_gateway.config import GatewayConfig, load_config
from web_router_gateway.config.schema_access import Credential
from web_router_gateway.config.schema_policy import Routing
from web_router_gateway.observability.constants import READY_PATH
from web_router_gateway.server.data import warn_unset_variables
from web_router_gateway.storage.store import open_store


@pytest.mark.parametrize("unset", ["vendor-a", None], ids=["one-unset", "all-set"])
def test_up_warns_of_each_unset_secret_by_name_and_still_becomes_ready(tmp_path: Path, unset: str | None) -> None:
    path, keys = _config(tmp_path), {_var(name): key for name, key in KEYS.items() if name != unset}
    env = _env(tmp_path / "data", WEB_ROUTER_GATEWAY_CONFIG=str(path), **keys)
    with open_store(GatewayConfig(data_dir=str(tmp_path / "data")), migrate_schema=True) as store:
        token = create_virtual_key(store.engine, team=TEAM).token
    process = _start(env, FAKE_UP)
    try:
        _wait_ready(env, process)
        ready = httpx.get(f"http://127.0.0.1:{env['WEB_ROUTER_GATEWAY_PORT']}{READY_PATH}").status_code
        called = _search(env, token)
    finally:
        process.send_signal(signal.SIGTERM)
        try:
            _, stderr = process.communicate(timeout=STARTUP_SECONDS)
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()
    warned = [line for line in stderr.splitlines() if "warning:" in line]
    assert ready == 200
    if unset is None:
        assert warned == [] and called.status_code == 200, called.text
    else:
        assert len(warned) == 1 and f"{_var(unset)} is not set" in warned[0] and f"credential {unset} " in warned[0]
        assert called.status_code == 503 and called.json()["error"]["code"] == "credentials_unavailable"
    assert not any(key in stderr for key in KEYS.values())


def test_a_blank_variable_warns_once_per_credential_using_it_and_a_file_reference_is_not_checked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for name, key in KEYS.items():
        monkeypatch.setenv(_var(name), "  " if name == "vendor-a" else key)
    config = load_config(str(_config(tmp_path))).config
    from_file = Credential(id="from-file", vendor="vendor-a", values={"api_key": f"file:{tmp_path / 'missing'}"})
    same_variable = Credential(id="same-variable", vendor="vendor-a", values={"api_key": f"env:{_var('vendor-a')}"})
    credentials = (*config.credentials, from_file, same_variable)
    warn_unset_variables(config.model_copy(update={"credentials": credentials}))
    warned = capsys.readouterr().err.splitlines()
    assert len(warned) == 2 and all(_var("vendor-a") in line for line in warned)
    assert any("credential same-variable " in line for line in warned)


def test_a_profiles_unset_variable_warns_naming_the_profile_and_a_file_reference_is_not_checked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for name, key in KEYS.items():
        monkeypatch.setenv(_var(name), key)
    monkeypatch.setenv("GW_TEST_BLANK", "  ")
    monkeypatch.setenv("GW_TEST_SET", "test-router-key")
    monkeypatch.delenv("GW_TEST_UNSET", raising=False)
    options = {"url": "https://router.example.com/route", "decision_cost_usd": 0}
    references = {
        "unset": "env:GW_TEST_UNSET",
        "blank": "env:GW_TEST_BLANK",
        "held": "env:GW_TEST_SET",
        "from-file": f"file:{tmp_path / 'missing'}",
    }
    profiles = [{"id": one, "router": "remote", "options": options, "secret": ref} for one, ref in references.items()]
    profiles.append({"id": "local", "router": "optimize_for", "options": {"optimize_for": "cost"}})  # takes no secret
    config = load_config(str(_config(tmp_path))).config
    for external in (False, True):  # off, no profile's key is used, so nothing is said of it
        assert capsys.readouterr().err == ""
        routing = Routing.model_validate({"external_routers": external, "profiles": profiles})
        warn_unset_variables(config.model_copy(update={"routing": routing}))

    blank, unset = capsys.readouterr().err.splitlines()
    assert "GW_TEST_BLANK is not set or is empty" in blank and "routing profile blank has no key; set it" in blank
    assert "GW_TEST_UNSET is not set or is empty" in unset and "routing profile unset has no key; set it" in unset
