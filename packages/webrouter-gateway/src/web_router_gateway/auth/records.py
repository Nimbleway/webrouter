"""Key rows in SQL: read one by its kid, mint, rotate, disable and re-enable.

Every write raises ``meta.config_version`` in the same transaction, so each process's key cache sees
the change at its next version check, within a second, even when another process made it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import Connection, Engine, Table, insert, select, update

from web_router_gateway.auth.keys import NewKey, Plane, generate
from web_router_gateway.config.networks import checked_network
from web_router_gateway.storage.engine import transaction
from web_router_gateway.storage.models import META_ROW, admin_key, member_key, meta, virtual_key

TABLES: dict[Plane, Table] = {Plane.DATA: virtual_key, Plane.ADMIN: admin_key, Plane.MEMBER: member_key}
# The column that switches a key off: a virtual key is disabled (and may come back), the others revoked for good.
OFF_COLUMN = {Plane.DATA: "disabled_at", Plane.ADMIN: "revoked_at", Plane.MEMBER: "revoked_at"}
MSG_REVOKE_IS_FINAL = "a revoked key cannot be switched back on; mint a new one instead"
MSG_NO_ROTATION = "a member credential is not rotated; issue a new one instead"
MSG_ALL_ADDRESSES = "{entry} allows every address; leave the key without ranges instead"
MAX_KEY_RANGES = 100  # every call re-reads a key's ranges, so a key holds only this many
MSG_TOO_MANY_RANGES = f"a key holds at most {MAX_KEY_RANGES} address ranges"


@dataclass(frozen=True)
class KeyRecord:
    """One key row, as authentication needs it. Times are timezone-aware UTC."""

    plane: Plane
    kid: str
    secret_hash: str = field(repr=False)
    previous_hash: str | None = field(repr=False)
    grace_until: datetime | None
    expires_at: datetime | None
    off_at: datetime | None
    deleted_at: datetime | None
    team: str | None
    owner: str | None
    actor: str | None
    scopes: frozenset[str]
    allowed_cidrs: tuple[str, ...] = ()
    issued_by: str | None = None


def load(connection: Connection, plane: Plane, kid: str) -> KeyRecord | None:
    table = TABLES[plane]
    row = connection.execute(select(table).where(table.c.kid == kid)).mappings().one_or_none()
    if row is None:
        return None
    return KeyRecord(
        plane=plane,
        kid=row["kid"],
        secret_hash=row["secret_hash"],
        previous_hash=row.get("previous_hash"),
        grace_until=utc(row.get("grace_until")),
        expires_at=utc(row["expires_at"]),
        off_at=utc(row[OFF_COLUMN[plane]]),
        deleted_at=utc(row.get("deleted_at")),
        team=row.get("team"),
        owner=row.get("owner"),
        actor=row.get("member") if plane is Plane.MEMBER else row.get("actor"),
        scopes=frozenset(str(row.get("scopes") or "").split()),
        allowed_cidrs=tuple(str(row.get("allowed_cidrs") or "").split()),
        issued_by=row.get("issued_by"),
    )


def config_version(connection: Connection) -> int:
    return int(connection.execute(select(meta.c.config_version).where(meta.c.id == META_ROW)).scalar_one())


def key_ranges(entries: Iterable[str]) -> tuple[str, ...]:
    """The ranges in their normal form, each once; raises ``ValueError`` naming a bad one."""
    ranges: dict[str, None] = {}
    for entry in entries:
        ranges[str(checked_network(entry, MSG_ALL_ADDRESSES))] = None
    if len(ranges) > MAX_KEY_RANGES:
        raise ValueError(MSG_TOO_MANY_RANGES)
    return tuple(ranges)


def create_virtual_key(
    engine: Engine | Connection,
    *,
    team: str,
    owner: str | None = None,
    alias: str | None = None,
    expires_at: datetime | None = None,
    allowed_cidrs: tuple[str, ...] = (),
    service_account: str | None = None,
    issued_by: str | None = None,
) -> NewKey:
    """Mint a ``wrk_`` key for ``team``; the returned token is the only copy of its secret.

    ``allowed_cidrs`` restricts the key to calls whose resolved client address is in those ranges.
    ``issued_by`` is the team member who made the key with their own credential.
    Given a ``Connection``, the key is written in the caller's open transaction. This layer stores
    what it is given: the admin operations check that the team and ``service_account`` are live.
    """
    ranges = " ".join(key_ranges(allowed_cidrs)) or None
    owned = {"team": team, "owner": owner, "alias": alias, "allowed_cidrs": ranges}
    # Left out when not given, so a key can still be seeded on an older schema.
    holders = {"service_account": service_account, "issued_by": issued_by}
    owned |= {column: holder for column, holder in holders.items() if holder is not None}
    return _create(engine, Plane.DATA, owned, expires_at)


def create_admin_key(
    engine: Engine | Connection, *, actor: str, scopes: tuple[str, ...] = (), expires_at: datetime | None = None
) -> NewKey:
    """Mint a ``wra_`` key for ``actor``; it opens the admin listener only.

    Given a ``Connection``, the key is written in the caller's open transaction.
    """
    return _create(engine, Plane.ADMIN, {"actor": actor, "scopes": " ".join(scopes)}, expires_at)


def rotate(engine: Engine, plane: Plane, kid: str, grace: timedelta) -> NewKey | None:
    """Give a key a new secret; the old one keeps working for ``grace``. ``None`` if no such key."""
    if plane is Plane.MEMBER:
        raise ValueError(MSG_NO_ROTATION)
    new = generate(plane, kid)
    table = TABLES[plane]
    # One statement, so two rotations at once cannot both start from the same old secret.
    values = {"previous_hash": table.c.secret_hash, "secret_hash": new.secret_hash}
    with engine.begin() as connection:
        statement = update(table).where(table.c.kid == kid).values(**values, grace_until=datetime.now(UTC) + grace)
        if not connection.execute(statement).rowcount:
            return None
        bump(connection)
    return new


def set_off(
    engine: Engine | Connection,
    plane: Plane,
    kid: str,
    off: bool,
    check: Callable[[Connection], object] | None = None,
    team: str | None = None,
) -> bool:
    """Disable (or revoke) a key, or switch a virtual key back on; ``False`` if no such key.

    ``check`` runs first in the same transaction, so a refusal it raises leaves the key as it was. With
    ``team``, a virtual key changes only while it is still in that team, the one ``check`` checked.
    """
    if plane is not Plane.DATA and not off:
        raise ValueError(MSG_REVOKE_IS_FINAL)
    table = TABLES[plane]
    with transaction(engine) as connection:
        if check is not None:
            check(connection)
        values = {OFF_COLUMN[plane]: datetime.now(UTC) if off else None}
        match = [table.c.kid == kid] if team is None else [table.c.kid == kid, table.c.team == team]
        changed = connection.execute(update(table).where(*match).values(**values)).rowcount
        if changed:
            bump(connection)
    return bool(changed)


def utc(moment: datetime | None) -> datetime | None:
    """SQLite hands timestamps back without a zone; they were written in UTC."""
    if moment is None or moment.tzinfo is not None:
        return moment
    return moment.replace(tzinfo=UTC)


def _create(
    engine: Engine | Connection, plane: Plane, owner: dict[str, str | None], expires_at: datetime | None
) -> NewKey:
    if expires_at is not None:
        if expires_at.tzinfo is None:
            raise ValueError("expires_at needs a timezone")
        expires_at = expires_at.astimezone(UTC)  # SQLite drops the zone without converting the time
    new = generate(plane)
    row = {"kid": new.kid, "secret_hash": new.secret_hash, "expires_at": expires_at, "created_at": datetime.now(UTC)}
    with transaction(engine) as connection:
        _insert(connection, plane, {**row, **owner})
    return new


def _insert(connection: Connection, plane: Plane, row: dict[str, object]) -> None:
    connection.execute(insert(TABLES[plane]).values(**row))
    bump(connection)  # caches remember unknown kids too; this tells them to look again


def bump(connection: Connection) -> None:
    """Raise ``meta.config_version``: every key cache drops what it holds within about a second."""
    connection.execute(update(meta).where(meta.c.id == META_ROW).values(config_version=meta.c.config_version + 1))
