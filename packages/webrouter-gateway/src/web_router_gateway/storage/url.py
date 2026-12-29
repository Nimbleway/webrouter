"""Which database the Gateway uses: ``database.url`` when set, else SQLite in the data folder.

PostgreSQL runs on pg8000, the pure-Python driver the Gateway installs, and SQLite on the standard
library's driver; a URL naming another driver is refused.
Errors name the scheme at most, never the URL, which may carry a password.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError

from web_router_gateway.config import GatewayConfig, resolve
from web_router_gateway.storage.errors import GatewayStoreError

DEFAULT_DATA_DIR = "~/.webrouter-gateway"
SQLITE_FILE = "gateway.sqlite3"
_POSTGRES_ALIASES = frozenset({"postgres", "postgresql"})
_POSTGRES_DRIVERS = frozenset({"", "pg8000"})
_SQLITE_DRIVERS = frozenset({"", "pysqlite"})

MSG_BAD_DATABASE_URL = "database.url is not a database URL"
MSG_UNSUPPORTED = "database.url uses {scheme!r}; the Gateway supports postgresql:// and sqlite:///<file>"
MSG_SQLITE_NEEDS_FILE = "a SQLite database must be a file on local disk, not in memory"


def data_dir(config: GatewayConfig) -> Path:
    """The data folder: ``data_dir`` from the configuration, else ``~/.webrouter-gateway``."""
    return Path(config.data_dir or DEFAULT_DATA_DIR).expanduser()


def database_url(config: GatewayConfig, environ: Mapping[str, str] | None = None) -> URL:
    """The database to open. Raises :class:`GatewayStoreError` for a URL the Gateway cannot use."""
    if config.database.url is None:
        return URL.create("sqlite", database=str(data_dir(config) / SQLITE_FILE))
    secret = resolve(config.database.url, environ).get_secret_value()
    return normalize(secret)


def normalize(text: str) -> URL:
    """Parse a database URL: PostgreSQL gets the pg8000 driver, and a SQLite path its ``~`` expanded."""
    try:
        url = make_url(text)
    except ArgumentError:
        raise GatewayStoreError(MSG_BAD_DATABASE_URL) from None
    backend, _, driver = url.drivername.lower().partition("+")
    if backend in _POSTGRES_ALIASES and driver in _POSTGRES_DRIVERS:
        return url.set(drivername="postgresql+pg8000")
    if backend == "sqlite" and driver in _SQLITE_DRIVERS:
        if url.host or not url.database or url.database == ":memory:" or url.database.startswith("file:"):
            raise GatewayStoreError(MSG_SQLITE_NEEDS_FILE)
        return url.set(drivername="sqlite", database=str(Path(url.database).expanduser()))
    raise GatewayStoreError(MSG_UNSUPPORTED.format(scheme=url.drivername))


def is_sqlite(url: URL) -> bool:
    backend: str = url.get_backend_name()
    return backend == "sqlite"


def sqlite_path(url: URL) -> Path:
    """The canonical database file: symlinks resolved, so two spellings of one file share one owner."""
    assert url.database is not None  # normalize() refuses a SQLite URL without a file
    return Path(url.database).expanduser().resolve()


def describe(url: URL) -> str:
    """A safe name for logs: backend, host and database only, never credentials or the query string."""
    where = f" on {url.host}" if url.host else ""
    return f"the {url.get_backend_name()} database {url.database}{where}"
