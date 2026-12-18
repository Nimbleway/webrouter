"""Storage tests run once on SQLite and once on PostgreSQL, each on an empty store of its own.

``tests.gateway.postgres`` finds the PostgreSQL server: the one ``WEBROUTER_TEST_POSTGRES_URL`` names,
or a throwaway container in CI. Each test gets a fresh database on it, dropped afterwards.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.gateway.postgres import scratch_database, session_server
from web_router_gateway.config import GatewayConfig

DATABASE_VARIABLE = "GW_TEST_DATABASE_URL"


@dataclass(frozen=True)
class Target:
    """One empty store: the configuration that opens it and the environment its reference reads."""

    dialect: str
    config: GatewayConfig
    environ: dict[str, str]


@pytest.fixture(scope="session")
def postgres_url() -> Iterator[str]:
    yield from session_server()


@pytest.fixture
def postgres_database(postgres_url: str) -> Iterator[str]:
    """A fresh, empty database on the test server; yields its URL and drops it afterwards."""
    with scratch_database(postgres_url, "gw_test") as url:
        yield url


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
