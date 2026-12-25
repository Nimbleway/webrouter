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
from sqlalchemy import Connection, Engine, Table, select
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
    MSG_NO_CHECK,
    MSG_NOT_STORED,
)
from web_router_gateway.storage.engine import transaction
from web_router_gateway.storage.models import KEY_CHECK_ROW, master_key_check, vendor_credential


class SecretsError(GatewayConfigError):
    """The encrypted store cannot be used; the message is safe to print and says what to do."""


@dataclass(frozen=True)
class Vault:
    """The store, opened with the master key its database was encrypted with."""

    engine: Engine
    _master: bytes = field(repr=False)

    def write(self, connection: Connection, credential_id: str, values: Mapping[str, str]) -> None:
        """Replace every value ``credential_id`` holds, in the caller's open transaction."""
        wrapped, ciphertext = envelope.encrypt(self._master, credential_id, json.dumps(dict(values)).encode())
        row = {"wrapped_key": wrapped, "ciphertext": ciphertext, "updated_at": datetime.now(UTC)}
        upsert = _insert(connection, vendor_credential).values(id=credential_id, **row)
        connection.execute(upsert.on_conflict_do_update(index_elements=["id"], set_=row))

    def read(self, credential_id: str) -> dict[str, str]:
        """The values, read from the database now. Raises :class:`SecretsError` if they are absent or do not open."""
        table = vendor_credential
        query = select(table.c.wrapped_key, table.c.ciphertext).where(table.c.id == credential_id)
        with _database_errors(), self.engine.connect() as connection:
            row = connection.execute(query).one_or_none()
        if row is None:
            raise SecretsError(MSG_NOT_STORED)
        try:
            plaintext = envelope.decrypt(self._master, credential_id, row.wrapped_key, row.ciphertext)
        except InvalidTag:
            raise SecretsError(MSG_DAMAGED) from None
        values: dict[str, str] = json.loads(plaintext)
        return values


def unlock(bind: Engine | Connection, config: GatewayConfig, environ: Mapping[str, str] | None = None) -> Vault | None:
    """The vault, its master key checked, or ``None`` while the database has never held a credential.

    Raises:
        SecretsError: the key is absent, malformed or not the one the database was encrypted with.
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
        master = master_key.read(config, environ)
    except GatewayConfigError as exc:
        raise SecretsError(MSG_KEY_LOST.format(reason=exc)) from None
    if not envelope.opens_check(master, sealed):
        raise SecretsError(MSG_KEY_WRONG)
    return Vault(bind.engine, master)


def bootstrap(bind: Engine | Connection, config: GatewayConfig, environ: Mapping[str, str] | None = None) -> Vault:
    """:func:`unlock`, or on a database that never held a credential, adopt ``secrets.master_key`` first.

    Given a connection, it adopts the key in the caller's transaction, so a write that fails leaves no key behind.
    """
    if (vault := unlock(bind, config, environ)) is not None:
        return vault
    sealed = envelope.seal_check(master_key.read(config, environ))
    with _database_errors(), transaction(bind) as connection:
        adopt = _insert(connection, master_key_check).values(id=KEY_CHECK_ROW, sealed=sealed)
        connection.execute(adopt.on_conflict_do_nothing())
    return bootstrap(bind, config, environ)  # another process may have adopted its key first: it must be this one


def _insert(connection: Connection, table: Table) -> postgresql.Insert | sqlite.Insert:
    return postgresql.insert(table) if connection.dialect.name == "postgresql" else sqlite.insert(table)


@contextmanager
def _database_errors() -> Iterator[None]:
    """Report a database failure by its kind alone: the driver's own text may quote the row or the server."""
    try:
        yield
    except SQLAlchemyError as exc:
        raise SecretsError(MSG_DATABASE.format(kind=type(exc).__name__)) from None
