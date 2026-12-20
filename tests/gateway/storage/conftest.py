"""Storage tests run once on SQLite and once on PostgreSQL, each on an empty store of its own.

PostgreSQL runs when ``WEBROUTER_TEST_POSTGRES_URL`` names a server the tests may create databases
on; each test gets a fresh database, dropped afterwards. Without it, the PostgreSQL half skips.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

from web_router_gateway.config import GatewayConfig
from web_router_gateway.storage.url import normalize

URL_VARIABLE = "WEBROUTER_TEST_POSTGRES_URL"
DATABASE_VARIABLE = "GW_TEST_DATABASE_URL"


@dataclass(frozen=True)
class Target:
    """One empty store: the configuration that opens it and the environment its reference reads."""

    dialect: str
    config: GatewayConfig
    environ: dict[str, str]


@pytest.fixture(scope="session")
def postgres_url() -> str:
    url = os.environ.get(URL_VARIABLE)
    if not url:
        pytest.skip(f"PostgreSQL storage tests skipped: set {URL_VARIABLE} to a server they may create databases on")
    return url


@pytest.fixture
def postgres_database(postgres_url: str) -> Iterator[str]:
    """A fresh, empty database on the test server; yields its URL and drops it afterwards."""
    server: URL = normalize(postgres_url)
    name = f"gw_test_{uuid.uuid4().hex[:12]}"
    admin = create_engine(server, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as connection:
            connection.execute(text(f'CREATE DATABASE "{name}"'))
        yield server.set(database=name).render_as_string(hide_password=False)
        with admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        admin.dispose()


def sqlite_target(data_dir: Path) -> Target:
    return Target("sqlite", GatewayConfig.model_validate({"data_dir": str(data_dir)}), {})


def postgres_target(url: str) -> Target:
    config = GatewayConfig.model_validate({"database": {"url": f"env:{DATABASE_VARIABLE}"}})
    return Target("postgres", config, {DATABASE_VARIABLE: url})


@pytest.fixture(params=["sqlite", "postgres"])
def target(request: pytest.FixtureRequest, tmp_path: Path) -> Target:
    if request.param == "sqlite":
        return sqlite_target(tmp_path / "data")
    return postgres_target(request.getfixturevalue("postgres_database"))
