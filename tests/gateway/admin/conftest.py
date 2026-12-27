"""Admin tests run on a migrated store, once on SQLite and once on PostgreSQL (when the server is set)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
import yaml
from sqlalchemy import Engine
from tests.gateway.auth.conftest import bearer, cache, clock, engine, postgres_database, target
from tests.gateway.storage.conftest import Target

from web_router_gateway.cli import main
from web_router_gateway.storage import Store, open_store
from web_router_gateway.storage.engine import create_store_engine
from web_router_gateway.storage.url import database_url, is_sqlite, sqlite_path

__all__ = ["bearer", "cache", "clock", "engine", "postgres_database", "target"]


class Cli:
    """Runs ``webrouter-gateway`` against the test's store, as an operator on the host would."""

    def __init__(
        self, target: Target, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ):
        self._config = tmp_path / "gateway.yaml"
        self._config.write_text(yaml.safe_dump(target.config.model_dump(mode="json", exclude_defaults=True)))
        for name, value in target.environ.items():
            monkeypatch.setenv(name, value)
        self._capsys = capsys
        self.target = target

    def use_timezone(self, zone: str) -> None:
        """Set ``budgets.timezone`` in the config the next commands read."""
        config = yaml.safe_load(self._config.read_text())
        config.setdefault("budgets", {})["timezone"] = zone
        self._config.write_text(yaml.safe_dump(config))

    def store(self) -> Store:
        """Open the store between commands, to look at what they wrote."""
        return open_store(self.target.config, environ=self.target.environ)

    def __call__(self, *argv: str) -> tuple[int, str, str]:
        code = main(["--config", str(self._config), *argv])
        out, err = self._capsys.readouterr()
        return code, out, err


@pytest.fixture
def cli(target: Target, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Cli:
    """A migrated store, left closed: each command owns SQLite only while it runs, as on a real host."""
    run = Cli(target, tmp_path, monkeypatch, capsys)
    assert run("migrate")[0] == 0
    return run


@pytest.fixture
def bare(target: Target) -> Iterator[Engine]:
    """An engine on the target's empty database, with no revision run yet."""
    url = database_url(target.config, target.environ)
    if is_sqlite(url):
        sqlite_path(url).parent.mkdir(parents=True, exist_ok=True)
    engine = create_store_engine(url)
    yield engine
    engine.dispose()
