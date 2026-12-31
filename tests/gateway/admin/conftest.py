"""Admin tests run on a migrated store, once on SQLite and once on PostgreSQL (when the server is set)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from sqlalchemy import Engine
from tests.gateway.auth.conftest import bearer, cache, clock, data_auth, engine, postgres_database, target
from tests.gateway.storage.conftest import Target

from web_router_gateway.admin import members, teams
from web_router_gateway.cli import main
from web_router_gateway.storage import Store, open_store

__all__ = ["bearer", "cache", "clock", "data_auth", "engine", "postgres_database", "target"]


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

    def use_teams(self, *ids: str) -> None:
        """Set ``teams`` in the config the next commands read: gateway.yaml's own, locked teams."""
        config = yaml.safe_load(self._config.read_text())
        config["teams"] = [{"id": team} for team in ids]
        self._config.write_text(yaml.safe_dump(config))

    def use_stored_credential(self, credential_id: str, **secrets: str) -> None:
        """Set one ``stored: true`` credential, and the ``secrets`` settings, in the config the next commands read."""
        config = yaml.safe_load(self._config.read_text())
        config["credentials"] = [{"id": credential_id, "vendor": "exa", "stored": True}]
        config["secrets"] = secrets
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
def kid(engine: Engine) -> str:
    """The credential of ``ana`` of team ``growth``, which allows one key."""
    teams.create_team(engine, "growth", ())
    teams.add_member(engine, "growth", "ana", ())
    _, shown = members.issue(engine, "growth", "ana", period="day", limit_usd="1", max_keys=1)
    return str(shown["kid"])
