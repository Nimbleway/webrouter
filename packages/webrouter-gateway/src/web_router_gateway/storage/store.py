"""Open the Gateway's database: own it (SQLite), migrate it when asked, and check this binary may serve it."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType

from sqlalchemy import Engine
from sqlalchemy.engine import URL
from sqlalchemy.exc import DBAPIError

from web_router_gateway.config import GatewayConfig
from web_router_gateway.storage import compat, migrate
from web_router_gateway.storage.compat import SchemaState
from web_router_gateway.storage.engine import create_store_engine
from web_router_gateway.storage.errors import GatewayStoreError
from web_router_gateway.storage.owner import SqliteOwner, acquire
from web_router_gateway.storage.url import database_url, is_sqlite, sqlite_path

MSG_UNREACHABLE = "cannot use the {backend} database: {reason}"
MSG_NO_FOLDER = "cannot own the SQLite database in {path}: {reason}"


@dataclass
class Store:
    """An open database. Close it, or use it as a context manager, to release the engine and the owner lock."""

    engine: Engine
    url: URL
    state: SchemaState
    before: SchemaState | None
    owner: SqliteOwner | None = None

    @property
    def migrated(self) -> bool:
        """Whether opening it changed the schema."""
        return self.before != self.state

    def close(self) -> None:
        _close(self.engine, self.owner)

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *_exc: type[BaseException] | BaseException | TracebackType | None) -> None:
        self.close()


def open_store(
    config: GatewayConfig, *, migrate_schema: bool = False, environ: Mapping[str, str] | None = None
) -> Store:
    """Open the configured database, or raise :class:`GatewayStoreError` with the fix.

    SQLite is owned by this process before anything touches it, and stays owned until the store
    closes. With ``migrate_schema``, pending revisions run first; otherwise an outdated schema is refused.
    """
    url = database_url(config, environ)
    owner: SqliteOwner | None = None
    if is_sqlite(url):
        # Lock and open one resolved file, so a symlink repointed later cannot swap the database.
        path = sqlite_path(url)
        url = url.set(database=str(path))
        owner = _own(path)
    engine: Engine | None = None
    try:
        engine = create_store_engine(url)
        if migrate_schema:
            before, state = migrate.upgrade(engine)
        else:
            with engine.connect() as connection:
                before = state = compat.read_state(connection)
        return Store(engine=engine, url=url, state=compat.check(state), before=before, owner=owner)
    except DBAPIError as exc:
        _close(engine, owner)
        raise GatewayStoreError(
            MSG_UNREACHABLE.format(backend=url.get_backend_name(), reason=driver_reason(exc))
        ) from None
    except BaseException:
        _close(engine, owner)
        raise


def _own(path: Path) -> SqliteOwner:
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        return acquire(path)
    except OSError as exc:
        raise GatewayStoreError(MSG_NO_FOLDER.format(path=path.parent, reason=exc.strerror or exc)) from None


def driver_reason(exc: DBAPIError) -> str:
    """The driver's own words: pg8000 gives the server's fields as a dict, whose ``M`` is the message."""
    args = exc.orig.args if exc.orig is not None else ()
    first = args[0] if args else ""
    text = str(first.get("M", "")) if isinstance(first, dict) else str(first)
    return text.splitlines()[0] if text else type(exc.orig).__name__


def _close(engine: Engine | None, owner: SqliteOwner | None) -> None:
    if engine is not None:
        engine.dispose()
    if owner is not None:
        owner.release()
