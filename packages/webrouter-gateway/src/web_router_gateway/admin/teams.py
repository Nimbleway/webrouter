"""Teams and their members: create, list, read and delete a team; add and remove its members.

A team set in gateway.yaml is locked: it cannot be created or deleted here, only in the file, though
its members and service accounts live in the database like any team's. A deleted team keeps its id,
so a later team cannot inherit its old keys' names. Deleting is refused while an enabled key or a live
service account is left in it. A member's credential, and the keys they made with it, end with their
membership.
"""

from __future__ import annotations

from collections.abc import Collection
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import ColumnElement, Connection, Engine, delete, insert, select, update
from sqlalchemy.exc import IntegrityError

from web_router_gateway.admin.errors import AdminCode, AdminError
from web_router_gateway.admin.keys import DEFAULT_TEAM, MAX_OWNER, NAME_PATTERN
from web_router_gateway.auth.records import bump
from web_router_gateway.storage.engine import transaction
from web_router_gateway.storage.models import member_key, service_account, team, team_member, virtual_key

MSG_BAD_TEAM = "a team id is 1 to 63 lowercase letters, digits, '-' or '_', starting with a letter or digit"
# Ids are not repeated in refusals: a mistyped id could be a pasted secret.
MSG_NO_TEAM = "no team has that id"
MSG_TEAM_TAKEN = "a team with that id exists, or did: a deleted team's id stays taken"
MSG_LOCKED = "gateway.yaml defines that team, so create or delete it there"
MSG_DEFAULT = f"team {DEFAULT_TEAM!r} holds the keys made without a team and cannot be deleted"
MSG_IN_USE = "disable the team's keys and revoke its service accounts before deleting it"
NAMED_KEYS = 20  # a refused delete names at most this many of the team's enabled keys
MSG_BAD_MEMBER = f"a member is 1 to {MAX_OWNER} characters"
MSG_NO_MEMBER = "the team has no such member"

Locked = Collection[str]


def check_team(team_id: str) -> str:
    if not NAME_PATTERN.fullmatch(team_id):
        raise AdminError(AdminCode.INVALID_REQUEST, MSG_BAD_TEAM)
    return team_id


def live_team(connection: Connection, team_id: str, locked: Locked) -> str:
    """``team_id`` if the team exists, its row locked until the caller's transaction ends.

    The lock keeps a key from being made in a team that a concurrent delete is removing: whichever
    runs second sees what the first wrote. A gateway.yaml team gets its row here, on its first write,
    and is live even when the admin API deleted it before the file named it: its row is restored then, so
    the team stays visible and deletable once the file drops it.
    """
    row = _locked_row(connection, team_id)
    if row is None and team_id in locked:
        try:
            with connection.begin_nested():  # a concurrent first write may insert the same row
                connection.execute(insert(team).values(id=team_id, created_at=datetime.now(UTC)))
        except IntegrityError:
            pass
        row = _locked_row(connection, team_id)
    if row is None or (row.deleted_at is not None and team_id not in locked):
        raise AdminError(AdminCode.TEAM_NOT_FOUND, MSG_NO_TEAM)
    if row.deleted_at is not None:
        connection.execute(update(team).where(team.c.id == team_id).values(deleted_at=None))
    return team_id


def create_team(engine: Engine | Connection, team_id: str, locked: Locked) -> dict[str, Any]:
    check_team(team_id)
    if team_id in locked:
        raise AdminError(AdminCode.TEAM_LOCKED, MSG_LOCKED)
    try:
        with transaction(engine) as connection:  # a deleted team's id stays taken: its row is still there
            connection.execute(insert(team).values(id=team_id, created_at=datetime.now(UTC)))
    except IntegrityError:
        raise AdminError(AdminCode.NAME_TAKEN, MSG_TEAM_TAKEN) from None
    with transaction(engine) as connection:
        return _view(connection, team_id, locked)


def list_teams(engine: Engine, locked: Locked) -> list[dict[str, Any]]:
    with engine.connect() as connection:
        stored = connection.execute(select(team.c.id).where(team.c.deleted_at.is_(None))).scalars()
        ids = sorted(set(stored) | set(locked))
        members: dict[str, list[str]] = {team_id: [] for team_id in ids}
        rows = select(team_member.c.team, team_member.c.member).where(team_member.c.team.in_(ids))
        for team_id, member in connection.execute(rows.order_by(team_member.c.member)):
            members[team_id].append(member)
        return [{"id": team_id, "locked": team_id in locked, "members": members[team_id]} for team_id in ids]


def check_live(connection: Connection, team_id: str, locked: Locked) -> None:
    """Refuse a team neither in gateway.yaml nor a live row; for reads: it writes nothing and takes no lock."""
    found = connection.execute(select(team.c.deleted_at).where(team.c.id == team_id)).one_or_none()
    if team_id not in locked and (found is None or found.deleted_at is not None):
        raise AdminError(AdminCode.TEAM_NOT_FOUND, MSG_NO_TEAM)


def read_team(engine: Engine, team_id: str, locked: Locked) -> dict[str, Any]:
    """The team's view; a read writes nothing and takes no row lock (on SQLite it still opens with BEGIN IMMEDIATE)."""
    with engine.connect() as connection:
        check_live(connection, team_id, locked)
        return _view(connection, team_id, locked)


def delete_team(engine: Engine | Connection, team_id: str, locked: Locked) -> None:
    if team_id in locked:
        raise AdminError(AdminCode.TEAM_LOCKED, MSG_LOCKED)
    if team_id == DEFAULT_TEAM:
        raise AdminError(AdminCode.TEAM_LOCKED, MSG_DEFAULT)
    with transaction(engine) as connection:
        live_team(connection, team_id, locked)
        enabled = (virtual_key.c.team == team_id, virtual_key.c.disabled_at.is_(None))
        if connection.execute(select(virtual_key.c.kid).where(*enabled).limit(1)).first():
            raise AdminError(AdminCode.TEAM_IN_USE, _in_use(connection, enabled))
        live = (service_account.c.team == team_id, service_account.c.revoked_at.is_(None))
        if connection.execute(select(service_account.c.name).where(*live).limit(1)).first():
            raise AdminError(AdminCode.TEAM_IN_USE, MSG_IN_USE)
        revoke_credentials(connection, member_key.c.team == team_id)
        connection.execute(delete(team_member).where(team_member.c.team == team_id))
        connection.execute(update(team).where(team.c.id == team_id).values(deleted_at=datetime.now(UTC)))
        bump(connection)


def _in_use(connection: Connection, enabled: tuple[Any, ...]) -> str:
    """The refusal, naming up to ``NAMED_KEYS`` of the enabled keys; a key made before keys had names is not named."""
    named = select(virtual_key.c.alias).where(*enabled, virtual_key.c.alias.is_not(None))
    names = connection.execute(named.order_by(virtual_key.c.alias).limit(NAMED_KEYS)).scalars().all()
    return f"{MSG_IN_USE}: {', '.join(names)}" if names else MSG_IN_USE


def add_member(engine: Engine | Connection, team_id: str, member: str, locked: Locked) -> dict[str, Any]:
    """Add ``member`` to the team; adding one already there changes nothing."""
    if not 0 < len(member) <= MAX_OWNER:
        raise AdminError(AdminCode.INVALID_REQUEST, MSG_BAD_MEMBER)
    with transaction(engine) as connection:
        live_team(connection, team_id, locked)
        if not is_member(connection, team_id, member):
            row = {"team": team_id, "member": member, "created_at": datetime.now(UTC)}
            connection.execute(insert(team_member).values(**row))
        return _view(connection, team_id, locked)


def remove_member(engine: Engine | Connection, team_id: str, member: str, locked: Locked) -> dict[str, Any]:
    """Remove ``member``; in the same transaction their credential is revoked and the keys they made are disabled."""
    with transaction(engine) as connection:
        live_team(connection, team_id, locked)
        gone = delete(team_member).where(team_member.c.team == team_id, team_member.c.member == member)
        if not connection.execute(gone).rowcount:
            raise AdminError(AdminCode.MEMBER_NOT_FOUND, MSG_NO_MEMBER)
        revoke_credentials(connection, member_key.c.team == team_id, member_key.c.member == member)
        # The keys first, then the version: every key change locks in that order, so none can deadlock with this.
        made = update(virtual_key).where(*member_keys(team_id, member))
        connection.execute(made.values(disabled_at=datetime.now(UTC)))
        bump(connection)
        return _view(connection, team_id, locked)


def member_keys(team_id: str, member: str) -> tuple[ColumnElement[bool], ...]:
    """Matches the enabled keys ``member`` made in the team."""
    return virtual_key.c.team == team_id, virtual_key.c.issued_by == member, virtual_key.c.disabled_at.is_(None)


def is_member(connection: Connection, team_id: str, member: str) -> bool:
    found = select(team_member.c.member).where(team_member.c.team == team_id, team_member.c.member == member)
    return connection.execute(found).first() is not None


def revoke_credentials(connection: Connection, *match: ColumnElement[bool]) -> bool:
    """Revoke the matching member credentials for good; whether any still stood.

    The caller raises the key-cache version, after its other key writes.
    """
    standing = update(member_key).where(*match, member_key.c.revoked_at.is_(None))
    return bool(connection.execute(standing.values(revoked_at=datetime.now(UTC))).rowcount)


def _view(connection: Connection, team_id: str, locked: Locked) -> dict[str, Any]:
    """The team as the admin shows it: its members and whether gateway.yaml locks it."""
    members = select(team_member.c.member).where(team_member.c.team == team_id).order_by(team_member.c.member)
    return {"id": team_id, "locked": team_id in locked, "members": list(connection.execute(members).scalars())}


def _locked_row(connection: Connection, team_id: str) -> Any:
    query = select(team.c.deleted_at).where(team.c.id == team_id).with_for_update()
    return connection.execute(query).one_or_none()
