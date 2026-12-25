"""Named virtual keys, each bound to one team: create one, find it by name, switch it off and on, move it.

A key made without a team belongs to :data:`DEFAULT_TEAM`. A name is unique in its team; the
database enforces it as well. A key belongs to a person (its owner) or to one of its team's
service accounts, never both.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from sqlalchemy import ColumnElement, Connection, Engine, RowMapping, select, update
from sqlalchemy.exc import IntegrityError

from web_router_gateway.admin.errors import AdminCode, AdminError
from web_router_gateway.auth import NewKey, Plane, create_virtual_key, set_off
from web_router_gateway.auth.records import MSG_ALL_ADDRESSES, MSG_TOO_MANY_RANGES, bump, key_ranges
from web_router_gateway.storage.engine import transaction
from web_router_gateway.storage.models import virtual_key

DEFAULT_TEAM = "default"
NAME_PATTERN = re.compile(r"[a-z0-9][a-z0-9_-]{0,62}")
MSG_BAD_NAME = "a key name is 1 to 63 lowercase letters, digits, '-' or '_', starting with a letter or digit"
MSG_NAME_TAKEN = "a key named {name!r} already exists in team {team!r}"
MAX_OWNER = 128  # the owner column
MSG_BAD_OWNER = f"an owner is at most {MAX_OWNER} characters"
# The name is not repeated: an operator who pastes a token by mistake must not see it echoed.
MSG_NOT_FOUND = "no key has that name in that team"
# The range parser names the bad entry; these do not, since a mistyped range could be a pasted secret.
MSG_BAD_RANGE = "each allowed client range is an IP address or CIDR range"
MSG_EVERY_ADDRESS = "an allowed client range may not cover every address; leave the key without ranges instead"
MSG_OWNER_OR_ACCOUNT = "a key belongs to an owner or to a service account, not both"


@dataclass(frozen=True)
class KeyInfo:
    """A key as the admin shows it: never its secret or hash."""

    kid: str
    name: str
    team: str
    owner: str | None
    enabled: bool
    allowed_cidrs: tuple[str, ...] = ()  # empty: any client address
    service_account: str | None = None
    issued_by: str | None = None  # the team member who made it with their own credential


def check_name(name: str) -> str:
    if not NAME_PATTERN.fullmatch(name):
        raise AdminError(AdminCode.INVALID_REQUEST, MSG_BAD_NAME)
    return name


def check_ranges(entries: Sequence[str]) -> tuple[str, ...]:
    """The key's allowed client ranges in their normal form, refused as an invalid request when one is bad."""
    try:
        return key_ranges(entries)
    except ValueError as exc:
        reason = str(exc)
        if reason != MSG_TOO_MANY_RANGES:
            every = {MSG_ALL_ADDRESSES.format(entry=entry) for entry in entries}
            reason = MSG_EVERY_ADDRESS if reason in every else MSG_BAD_RANGE
        raise AdminError(AdminCode.INVALID_REQUEST, reason) from None


def create_key(
    engine: Engine | Connection,
    name: str,
    *,
    team: str = DEFAULT_TEAM,
    owner: str | None = None,
    service_account: str | None = None,
    allowed_cidrs: Sequence[str] = (),
    issued_by: str | None = None,
) -> NewKey:
    """Mint a named ``wrk_`` key; the returned token is the only copy of its secret.

    A key's ranges cannot be changed later: disable it and create a new key under a new name.

    The caller checks that ``team`` and ``service_account`` exist. Given a ``Connection``, the key is
    written in the caller's open transaction.
    """
    check_name(name)
    if owner is not None and service_account is not None:
        raise AdminError(AdminCode.INVALID_REQUEST, MSG_OWNER_OR_ACCOUNT)
    if owner is not None and len(owner) > MAX_OWNER:
        raise AdminError(AdminCode.INVALID_REQUEST, MSG_BAD_OWNER)
    ranges = check_ranges(allowed_cidrs)
    try:
        return create_virtual_key(
            engine,
            team=team,
            owner=owner,
            service_account=service_account,
            alias=name,
            allowed_cidrs=ranges,
            issued_by=issued_by,
        )
    except IntegrityError:  # the unique (team, alias) index: the name is taken
        raise AdminError(AdminCode.NAME_TAKEN, MSG_NAME_TAKEN.format(name=name, team=team)) from None


def find_key(engine: Engine | Connection, name: str, team: str = DEFAULT_TEAM) -> KeyInfo:
    key = _info(_row(engine, virtual_key.c.team == team, virtual_key.c.alias == name))
    if key is None:
        raise AdminError(AdminCode.KEY_NOT_FOUND, MSG_NOT_FOUND)
    return key


def key_by_kid(engine: Engine, kid: str) -> KeyInfo | None:
    """The key with key id ``kid``, in whichever team; ``None`` once it is deleted."""
    return _info(_row(engine, virtual_key.c.kid == kid))


def set_enabled(
    engine: Engine | Connection,
    name: str,
    enabled: bool,
    team: str = DEFAULT_TEAM,
    check: Callable[[Connection], object] | None = None,
) -> KeyInfo:
    """Disable or re-enable a key by name; every process stops (or resumes) honouring it within a second.

    ``check`` runs in the same transaction as the change, before it, and may refuse it.
    """
    key = find_key(engine, name, team)
    if not set_off(engine, Plane.DATA, key.kid, off=not enabled, check=check, team=team):  # not if it moved
        raise AdminError(AdminCode.KEY_NOT_FOUND, MSG_NOT_FOUND)
    return find_key(engine, name, team)


def move_key(connection: Connection, key: KeyInfo, to: str) -> KeyInfo:
    """Put ``key`` in team ``to`` in the caller's open transaction and return it as it now stands there.

    The caller checks that ``to`` is live.
    """
    mine = (virtual_key.c.kid == key.kid, virtual_key.c.team == key.team)
    try:
        moved = connection.execute(update(virtual_key).where(*mine).values(team=to)).rowcount
    except IntegrityError:  # the unique (team, alias) index: the name is taken there
        raise AdminError(AdminCode.NAME_TAKEN, MSG_NAME_TAKEN.format(name=key.name, team=to)) from None
    found = _info(connection.execute(select(virtual_key).where(virtual_key.c.kid == key.kid)).mappings().one())
    if not moved or found is None:  # another move took it first
        raise AdminError(AdminCode.KEY_NOT_FOUND, MSG_NOT_FOUND)
    bump(connection)
    return found


def _info(row: RowMapping | None) -> KeyInfo | None:
    if row is None or row["deleted_at"] is not None:
        return None
    ranges = tuple(str(row["allowed_cidrs"] or "").split())
    enabled = row["disabled_at"] is None
    holders = {"service_account": row["service_account"], "issued_by": row["issued_by"]}
    return KeyInfo(row["kid"], row["alias"], row["team"], row["owner"], enabled, ranges, **holders)


def _row(engine: Engine | Connection, *match: ColumnElement[bool]) -> RowMapping | None:
    query = select(virtual_key).where(*match)
    with transaction(engine) as connection:
        return connection.execute(query).mappings().one_or_none()
