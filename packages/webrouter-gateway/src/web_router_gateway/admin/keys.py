"""Named virtual keys in the implicit team: create one, find it by name, switch it off and on.

Until teams arrive every key belongs to :data:`DEFAULT_TEAM`, so the ownership model stays the
same when they do. A name is unique in its team; the database enforces it as well.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy import Connection, Engine, RowMapping, select
from sqlalchemy.exc import IntegrityError

from web_router_gateway.admin.errors import AdminCode, AdminError
from web_router_gateway.auth import NewKey, Plane, create_virtual_key, set_off
from web_router_gateway.storage.models import virtual_key

DEFAULT_TEAM = "default"
NAME_PATTERN = re.compile(r"[a-z0-9][a-z0-9_-]{0,62}")
MSG_BAD_NAME = "a key name is 1 to 63 lowercase letters, digits, '-' or '_', starting with a letter or digit"
MSG_NAME_TAKEN = "a key named {name!r} already exists in team {team!r}"
MAX_OWNER = 128  # the owner column
MSG_BAD_OWNER = f"an owner is at most {MAX_OWNER} characters"
# The name is not repeated: an operator who pastes a token by mistake must not see it echoed.
MSG_NOT_FOUND = "no key has that name in team {team!r}"


@dataclass(frozen=True)
class KeyInfo:
    """A key as the admin shows it: never its secret or hash."""

    kid: str
    name: str
    team: str
    owner: str | None
    enabled: bool


def check_name(name: str) -> str:
    if not NAME_PATTERN.fullmatch(name):
        raise AdminError(AdminCode.INVALID_REQUEST, MSG_BAD_NAME)
    return name


def create_key(engine: Engine | Connection, name: str, *, owner: str | None = None) -> NewKey:
    """Mint a named ``wrk_`` key; the returned token is the only copy of its secret.

    Given a ``Connection``, the key is written in the caller's open transaction.
    """
    check_name(name)
    if owner is not None and len(owner) > MAX_OWNER:
        raise AdminError(AdminCode.INVALID_REQUEST, MSG_BAD_OWNER)
    try:
        return create_virtual_key(engine, team=DEFAULT_TEAM, owner=owner, alias=name)
    except IntegrityError:  # the unique (team, alias) index: the name is taken
        raise AdminError(AdminCode.NAME_TAKEN, MSG_NAME_TAKEN.format(name=name, team=DEFAULT_TEAM)) from None


def find_key(engine: Engine, name: str) -> KeyInfo:
    row = _row(engine, name)
    if row is None or row["deleted_at"] is not None:
        raise AdminError(AdminCode.KEY_NOT_FOUND, MSG_NOT_FOUND.format(team=DEFAULT_TEAM))
    return KeyInfo(row["kid"], row["alias"], row["team"], row["owner"], enabled=row["disabled_at"] is None)


def set_enabled(engine: Engine, name: str, enabled: bool) -> KeyInfo:
    """Disable or re-enable a key by name; every process stops (or resumes) honouring it within a second."""
    key = find_key(engine, name)
    if not set_off(engine, Plane.DATA, key.kid, off=not enabled):
        raise AdminError(AdminCode.KEY_NOT_FOUND, MSG_NOT_FOUND.format(team=DEFAULT_TEAM))
    return find_key(engine, name)


def _row(engine: Engine, name: str) -> RowMapping | None:
    query = select(virtual_key).where(virtual_key.c.team == DEFAULT_TEAM, virtual_key.c.alias == name)
    with engine.connect() as connection:
        return connection.execute(query).mappings().one_or_none()
