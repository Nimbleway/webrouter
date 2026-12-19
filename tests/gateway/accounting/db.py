"""Connections to a migrated Gateway database, for tests that also read the ledger with raw SQL.

Each ``Db`` wraps one SQLAlchemy connection: the Gateway's budget functions get the connection
itself, and the audit reads rows with ``?`` placeholders, turned into pg8000's ``%s`` here.
SQLite opens every transaction with ``BEGIN IMMEDIATE``, as the Gateway's own engine does.
Engines use no pool, so each worker in a concurrency test gets its own database connection.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any, Literal

from sqlalchemy import Connection, Engine, create_engine, event
from sqlalchemy.exc import DBAPIError, InvalidRequestError
from sqlalchemy.pool import NullPool

from web_router_gateway.storage.engine import sqlite_connect
from web_router_gateway.storage.url import normalize

Dialect = Literal["sqlite", "postgres"]


class Db:
    """A single connection, used by one thread at a time."""

    def __init__(self, connection: Connection) -> None:
        self.connection = connection
        self.dialect: Dialect = "postgres" if connection.dialect.name == "postgresql" else "sqlite"
        # The driver's own connection, so a crash test can cut it under SQLAlchemy.
        self.conn: Any = connection.connection.dbapi_connection
        self._in_tx = False

    def execute(self, sql: str, params: Sequence[Any] = ()) -> Any:
        if self.dialect == "postgres":
            sql = sql.replace("?", "%s")
        return self.connection.exec_driver_sql(sql, tuple(params))

    def rows(self, sql: str, params: Sequence[Any] = ()) -> list[tuple[Any, ...]]:
        """Run a read; outside a transaction it ends the one the read opened."""
        found = [tuple(row) for row in self.execute(sql, params).fetchall()]
        if not self._in_tx:
            self.commit()
        return found

    @contextmanager
    def transaction(self) -> Iterator[Db]:
        """Commit on success; roll back every change on any exception."""
        with self.connection.begin():
            self._in_tx = True
            try:
                yield self
            finally:
                self._in_tx = False

    def commit(self) -> None:
        if self.connection.in_transaction():
            self.connection.commit()

    def close(self) -> None:
        self.connection.close()


class Store:
    """One empty, migrated ledger and the connections opened to it."""

    def __init__(self, dialect: Dialect, engine: Engine) -> None:
        self.dialect = dialect
        self.engine = engine
        self._opened: list[Db] = []
        self.db = self.connect()

    def connect(self) -> Db:
        db = Db(self.engine.connect())
        self._opened.append(db)
        return db

    def close(self) -> None:
        for db in self._opened:
            # A connection a crash test killed raises on close; anything else still fails.
            with contextlib.suppress(DBAPIError, InvalidRequestError):
                db.close()
        self.engine.dispose()


def sqlite_engine(path: str) -> Engine:
    """WAL, foreign keys and ``BEGIN IMMEDIATE``, as the Gateway configures SQLite."""
    connect_args = {"timeout": 60, "check_same_thread": False}
    engine = create_engine(f"sqlite:///{path}", poolclass=NullPool, connect_args=connect_args)
    event.listen(engine, "connect", sqlite_connect)
    event.listen(engine, "begin", lambda connection: connection.exec_driver_sql("BEGIN IMMEDIATE"))
    return engine


def postgres_engine(url: str) -> Engine:
    return create_engine(normalize(url), poolclass=NullPool)
