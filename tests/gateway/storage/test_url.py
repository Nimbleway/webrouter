"""Which database a configuration names, and the URLs the Gateway refuses without echoing them."""

from __future__ import annotations

from pathlib import Path

import pytest

from web_router_gateway.config import GatewayConfig
from web_router_gateway.errors import GatewayConfigError
from web_router_gateway.storage import GatewayStoreError
from web_router_gateway.storage.url import database_url, describe, normalize

SECRET = "s3cret-pass"


def _config(url_ref: str | None = None, data_dir: str | None = None) -> GatewayConfig:
    return GatewayConfig.model_validate({"data_dir": data_dir, "database": {"url": url_ref}})


def test_the_default_is_sqlite_in_the_data_folder(tmp_path: Path) -> None:
    url = database_url(_config(data_dir=str(tmp_path)))
    assert url.drivername == "sqlite"
    assert url.database == str(tmp_path / "gateway.sqlite3")


def test_the_default_data_folder_is_in_the_home_directory(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    assert database_url(_config()).database == str(tmp_path / ".webrouter-gateway" / "gateway.sqlite3")


@pytest.mark.parametrize(
    ("given", "driver"),
    [
        ("postgresql://u:p@db/gw", "postgresql+pg8000"),
        ("postgres://u:p@db/gw", "postgresql+pg8000"),
        ("postgresql+pg8000://u:p@db/gw", "postgresql+pg8000"),
        ("sqlite:////var/lib/gw.sqlite3", "sqlite"),
        ("SQLite+pysqlite:////var/lib/gw.sqlite3", "sqlite"),
    ],
)
def test_supported_urls(given: str, driver: str) -> None:
    assert normalize(given).drivername == driver


def test_a_sqlite_path_in_the_home_directory_is_expanded(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    assert normalize("sqlite:///~/gw.sqlite3").database == str(tmp_path / "gw.sqlite3")


def test_the_url_comes_from_its_reference() -> None:
    url = database_url(_config("env:DB"), {"DB": f"postgresql://gw:{SECRET}@db:5432/gw"})
    assert (url.drivername, url.host, url.password) == ("postgresql+pg8000", "db", SECRET)


def test_an_unset_reference_names_the_variable() -> None:
    with pytest.raises(GatewayConfigError, match="DB is not set"):
        database_url(_config("env:DB"), {})


@pytest.mark.parametrize(
    ("given", "message"),
    [
        ("sqlite://", "file on local disk"),
        ("sqlite:///:memory:", "file on local disk"),
        ("sqlite:///file:gw.sqlite3?uri=true", "file on local disk"),
        ("sqlite://fileserver/gw.sqlite3", "file on local disk"),
        (f"postgresql+psycopg://gw:{SECRET}@db/gw", "uses 'postgresql\\+psycopg'"),
        ("sqlite+aiosqlite:////var/lib/gw.sqlite3", "uses 'sqlite\\+aiosqlite'"),
        (f"not a url {SECRET}", "not a database URL"),
    ],
)
def test_refused_urls_never_echo_the_secret(given: str, message: str) -> None:
    with pytest.raises(GatewayStoreError, match=message) as caught:
        database_url(_config("env:DB"), {"DB": given})
    assert SECRET not in str(caught.value)


def test_describe_names_backend_host_and_database_only() -> None:
    url = normalize(f"postgresql://gw:{SECRET}@db.example.com:5432/gw?password={SECRET}&sslmode=require")
    assert describe(url) == "the postgresql database gw on db.example.com"
