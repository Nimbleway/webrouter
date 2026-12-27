"""The encrypted credential store: check the master key first, then read and write credentials with it.

Building a credential pool calls :func:`unlock`: a database that holds encrypted credentials stops it
when the master key is absent or is another one. Only :func:`bootstrap`, on a database that has never
held a credential, adopts the configured key as that database's own.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime

from cryptography.exceptions import InvalidTag
from sqlalchemy import Connection, Engine, Table, select, update
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.exc import SQLAlchemyError

from web_router_gateway.config import GatewayConfig
from web_router_gateway.errors import GatewayConfigError
from web_router_gateway.secrets import envelope, master_key
from web_router_gateway.secrets.constants import (
    MSG_DAMAGED,
    MSG_DATABASE,
    MSG_KEY_LOST,
    MSG_KEY_WRONG,
    MSG_KEYS_WRONG,
    MSG_NO_CHECK,
    MSG_NOT_STORED,
    MSG_ROTATE_DAMAGED,
)
from web_router_gateway.storage.engine import transaction
from web_router_gateway.storage.models import KEY_CHECK_ROW, master_key_check, vendor_credential


class SecretsError(GatewayConfigError):
    """The encrypted store cannot be used; the message is safe to print and says what to do."""


@dataclass(frozen=True)
class Vault:
    """The store, opened with the configured master keys, one of which its database was encrypted with."""

    engine: Engine
    _keys: tuple[bytes, ...] = field(repr=False)

    def write(self, credential_id: str, values: Mapping[str, str], connection: Connection | None = None) -> None:
        """Replace every value ``credential_id`` holds, under the key the database uses now.

        Given a connection, it writes in the caller's transaction.
        """
        with _database_errors(), transaction(connection or self.engine) as current:
            master = self._key_in_use(current)
            wrapped, ciphertext = envelope.encrypt(master, credential_id, json.dumps(dict(values)).encode())
            row = {"wrapped_key": wrapped, "ciphertext": ciphertext, "updated_at": datetime.now(UTC)}
            upsert = _insert(current, vendor_credential).values(id=credential_id, **row)
            current.execute(upsert.on_conflict_do_update(index_elements=["id"], set_=row))

    def read(self, credential_id: str) -> dict[str, str]:
        """The values, read from the database now. Raises :class:`SecretsError` if they are absent or do not open."""
        table = vendor_credential
        query = select(table.c.wrapped_key, table.c.ciphertext).where(table.c.id == credential_id)
        with _database_errors(), self.engine.connect() as connection:
            row = connection.execute(query).one_or_none()
        if row is None:
            raise SecretsError(MSG_NOT_STORED)
        for key in self._keys:  # a rotation may commit at any moment, so either may have wrapped this row
            try:
                values: dict[str, str] = json.loads(envelope.decrypt(key, credential_id, *row))
                return values
            except InvalidTag:
                continue
        with _database_errors(), self.engine.connect() as connection:
            self._key_in_use(connection)  # refuses when a rotation left this process without the key
        raise SecretsError(MSG_DAMAGED)

    def rotate(self, connection: Connection | None = None) -> int | None:
        """Rewrap every credential under the first key, all in one transaction, so a stop part way changes nothing.

        Returns how many it rewrapped, or ``None`` when the database already uses that key. Given a connection,
        it rotates in the caller's transaction.
        """
        new, table = self._keys[0], vendor_credential
        with _database_errors(), transaction(connection or self.engine) as current:
            old = self._key_in_use(current, rotating=True)
            if old == new:
                return None
            rows = current.execute(select(table.c.id, table.c.wrapped_key)).all()
            for credential_id, wrapped in rows:
                try:
                    rewrapped = envelope.rewrap(old, new, credential_id, wrapped)
                except InvalidTag:
                    raise SecretsError(MSG_ROTATE_DAMAGED.format(id=credential_id)) from None
                current.execute(update(table).where(table.c.id == credential_id).values(wrapped_key=rewrapped))
            current.execute(update(master_key_check).values(sealed=envelope.seal_check(new)))
        return len(rows)

    def _key_in_use(self, connection: Connection, *, rotating: bool = False) -> bytes:
        """The key the database uses, locked until the transaction ends: writes share the lock, a rotation does not."""
        query = select(master_key_check.c.sealed).with_for_update(read=not rotating)
        return _opening(self._keys, connection.execute(query).scalar_one())


def unlock(bind: Engine | Connection, config: GatewayConfig, environ: Mapping[str, str] | None = None) -> Vault | None:
    """The vault, its master key checked, or ``None`` while the database has never held a credential.

    Raises:
        SecretsError: a key is absent or malformed, or none is the one the database was encrypted with.
    """
    with _database_errors(), transaction(bind) as connection:
        # Credentials first: a first write may commit its check and its credential between these reads.
        holds_any = connection.execute(select(vendor_credential.c.id).limit(1)).first() is not None
        sealed = connection.execute(select(master_key_check.c.sealed)).scalar_one_or_none()
    if sealed is None:
        if holds_any:
            raise SecretsError(MSG_NO_CHECK)
        return None
    try:
        keys = master_key.held(config, environ)
    except GatewayConfigError as exc:
        raise SecretsError(MSG_KEY_LOST.format(reason=exc)) from None
    _opening(keys, sealed)
    return Vault(bind.engine, keys)


def bootstrap(bind: Engine | Connection, config: GatewayConfig, environ: Mapping[str, str] | None = None) -> Vault:
    """:func:`unlock`, or on a database that never held a credential, adopt ``secrets.master_key`` first.

    Given a connection, it adopts the key in the caller's transaction, so a write that fails leaves no key behind.
    """
    if (vault := unlock(bind, config, environ)) is not None:
        return vault
    sealed = envelope.seal_check(master_key.held(config, environ)[0])
    with _database_errors(), transaction(bind) as connection:
        adopt = _insert(connection, master_key_check).values(id=KEY_CHECK_ROW, sealed=sealed)
        connection.execute(adopt.on_conflict_do_nothing())
    return bootstrap(bind, config, environ)  # another process may have adopted its key first: it must be this one


def _insert(connection: Connection, table: Table) -> postgresql.Insert | sqlite.Insert:
    return postgresql.insert(table) if connection.dialect.name == "postgresql" else sqlite.insert(table)


def _opening(keys: tuple[bytes, ...], sealed: bytes) -> bytes:
    """The key that opens the database's check."""
    for key in keys:
        if envelope.opens_check(key, sealed):
            return key
    raise SecretsError(MSG_KEY_WRONG if len(keys) == 1 else MSG_KEYS_WRONG)


@contextmanager
def _database_errors() -> Iterator[None]:
    """Report a database failure by its kind alone: the driver's own text may quote the row or the server."""
    try:
        yield
    except SQLAlchemyError as exc:
        raise SecretsError(MSG_DATABASE.format(kind=type(exc).__name__)) from None
