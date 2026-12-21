"""``webrouter-gateway migrate`` creates the schema, repeats safely, and reports failures without secrets."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.gateway.storage.conftest import postgres_target, sqlite_target
from web_router_gateway.cli import main
from web_router_gateway.storage import SCHEMA_VERSION, GatewayStoreError, open_store
from web_router_gateway.storage.command import EXIT_STORE


def _migrate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> int:
    monkeypatch.setenv("WEB_ROUTER_GATEWAY_DATA_DIR", str(tmp_path))
    return main(["migrate"])


def test_migrate_creates_then_reports_the_schema(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _migrate(tmp_path, monkeypatch) == 0
    assert f"migrated the sqlite database {tmp_path.resolve() / 'gateway.sqlite3'} to" in capsys.readouterr().out
    assert _migrate(tmp_path, monkeypatch) == 0
    assert f"is already at schema version {SCHEMA_VERSION}" in capsys.readouterr().out


def test_migrate_prints_no_query_string(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    database = tmp_path / "gw.sqlite3"
    monkeypatch.setenv("WEB_ROUTER_GATEWAY_DATABASE_URL", f"sqlite:///{database}?timeout=5")
    assert main(["migrate"]) == 0
    out = capsys.readouterr().out
    assert str(database.resolve()) in out
    assert "timeout" not in out


def test_migrate_refuses_while_another_process_owns_sqlite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with open_store(sqlite_target(tmp_path).config, migrate_schema=True):
        assert _migrate(tmp_path, monkeypatch) == EXIT_STORE
    assert "another webrouter-gateway process owns" in capsys.readouterr().err


def test_an_unreachable_database_fails_without_its_password(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Port 1 on loopback refuses at once, so nothing waits on a timeout.
    monkeypatch.setenv("WEB_ROUTER_GATEWAY_DATABASE_URL", "postgresql://gw:hunter2-secret@127.0.0.1:1/gw")
    assert main(["migrate"]) == EXIT_STORE
    err = capsys.readouterr().err
    assert "cannot use the postgresql database" in err
    assert "hunter2-secret" not in err


def test_a_missing_postgres_database_is_named_in_plain_words(postgres_database: str) -> None:
    missing = postgres_target(postgres_database.rsplit("/", 1)[0] + "/gw_test_missing")
    with pytest.raises(GatewayStoreError) as caught:
        open_store(missing.config, environ=missing.environ)
    assert str(caught.value) == 'cannot use the postgresql database: database "gw_test_missing" does not exist'
