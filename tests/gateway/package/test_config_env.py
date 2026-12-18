"""WEB_ROUTER_GATEWAY_* variables: they fill gaps, never silently override the file, and never hold a secret."""

from __future__ import annotations

import pytest

from tests.gateway.package.conftest import WriteConfig
from web_router_gateway.config import load_config
from web_router_gateway.errors import GatewayConfigError


def test_variables_set_listeners_logs_and_proxies() -> None:
    config = load_config(
        environ={
            "WEB_ROUTER_GATEWAY_HOST": "0.0.0.0",
            "WEB_ROUTER_GATEWAY_PORT": "8080",
            "WEB_ROUTER_GATEWAY_ADMIN_PORT": "8081",
            "WEB_ROUTER_GATEWAY_CLIENT_IP_MODE": "forwarded",
            "WEB_ROUTER_GATEWAY_TRUSTED_PROXIES": "172.18.0.2, 10.0.0.0/8",
            "WEB_ROUTER_GATEWAY_LOG_FORMAT": "json",
            "WEB_ROUTER_GATEWAY_DATA_DIR": "/var/lib/webrouter-gateway",
        }
    ).config
    assert (config.server.data.host, config.server.data.port, config.server.admin.port) == ("0.0.0.0", 8080, 8081)
    assert config.server.client_ip.trusted_proxies == ("172.18.0.2", "10.0.0.0/8")
    assert config.logging.format == "json"
    assert config.data_dir == "/var/lib/webrouter-gateway"


def test_a_variable_that_disagrees_with_the_file_is_an_error(write_config: WriteConfig) -> None:
    path = write_config("server: {data: {host: 127.0.0.1, port: 4000}}\n")
    with pytest.raises(GatewayConfigError, match=r"WEB_ROUTER_GATEWAY_PORT disagrees with server\.data\.port"):
        load_config(path, environ={"WEB_ROUTER_GATEWAY_PORT": "5000"})


def test_a_variable_that_agrees_with_the_file_is_fine(write_config: WriteConfig) -> None:
    path = write_config("server: {data: {host: 127.0.0.1, port: 4000}}\n")
    assert load_config(path, environ={"WEB_ROUTER_GATEWAY_PORT": "4000"}).config.server.data.port == 4000


def test_an_empty_variable_counts_as_unset() -> None:
    assert load_config(environ={"WEB_ROUTER_GATEWAY_PORT": ""}).config.server.data.port == 4000


def test_secret_variables_become_references_to_themselves() -> None:
    environ = {
        "WEB_ROUTER_GATEWAY_DATABASE_URL": "postgresql://gateway:s3cret@db/gateway",
        "WEB_ROUTER_GATEWAY_MASTER_KEY": "bWFzdGVy",
    }
    config = load_config(environ=environ).config
    assert config.database.url == "env:WEB_ROUTER_GATEWAY_DATABASE_URL"
    assert config.secrets.master_key == "env:WEB_ROUTER_GATEWAY_MASTER_KEY"
    assert "s3cret" not in config.model_dump_json()


def test_a_master_key_file_variable_becomes_a_file_reference() -> None:
    config = load_config(environ={"WEB_ROUTER_GATEWAY_MASTER_KEY_FILE": "/run/secrets/master"}).config
    assert config.secrets.master_key == "file:/run/secrets/master"


def test_both_master_key_variables_are_refused() -> None:
    with pytest.raises(GatewayConfigError, match="not both"):
        load_config(environ={"WEB_ROUTER_GATEWAY_MASTER_KEY": "a", "WEB_ROUTER_GATEWAY_MASTER_KEY_FILE": "/k"})


def test_the_file_reference_wins_over_a_secret_variable(write_config: WriteConfig) -> None:
    path = write_config("database: {url: 'file:/run/secrets/database_url'}\n")
    config = load_config(path, environ={"WEB_ROUTER_GATEWAY_DATABASE_URL": "sqlite:///x"}).config
    assert config.database.url == "file:/run/secrets/database_url"


def test_a_malformed_section_is_reported_not_overwritten(write_config: WriteConfig) -> None:
    with pytest.raises(GatewayConfigError, match=r"server\.data"):
        load_config(write_config("server: {data: 4000}\n"), environ={"WEB_ROUTER_GATEWAY_HOST": "0.0.0.0"})


def test_an_agreeing_list_variable_is_fine(write_config: WriteConfig) -> None:
    path = write_config("server: {client_ip: {mode: forwarded, trusted_proxies: [10.0.0.1, 10.0.0.2]}}\n")
    loaded = load_config(path, environ={"WEB_ROUTER_GATEWAY_TRUSTED_PROXIES": "10.0.0.1,10.0.0.2"})
    assert loaded.config.server.client_ip.trusted_proxies == ("10.0.0.1", "10.0.0.2")


def test_a_null_in_the_file_counts_as_unset(write_config: WriteConfig) -> None:
    loaded = load_config(write_config("logging: {format: null}\n"), environ={"WEB_ROUTER_GATEWAY_LOG_FORMAT": "json"})
    assert loaded.config.logging.format == "json"
    assert load_config(write_config("data_dir: null\n"), environ={}).locked == frozenset()
