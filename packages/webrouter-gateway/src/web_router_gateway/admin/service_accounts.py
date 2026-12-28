"""Service accounts: holders of keys for a team rather than a named person, such as a bot or CI.

A service account belongs to one team. Revoking it disables every key it holds in the same
transaction, and every process stops honouring them within about a second, without a restart.
A revoked account stays revoked, and its keys cannot be switched back on.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Connection, Engine, insert, select, update

from web_router_gateway.admin.errors import AdminCode, AdminError
from web_router_gateway.admin.keys import NAME_PATTERN, NAME_RULE
from web_router_gateway.admin.teams import Locked, check_live, live_team, lock_team
from web_router_gateway.auth.records import bump
from web_router_gateway.storage.engine import transaction
from web_router_gateway.storage.models import service_account, virtual_key

MSG_BAD_ACCOUNT = f"a service account name is {NAME_RULE}"
MSG_TAKEN = "the team has a service account with that name, or had: a revoked one's name stays taken"
MSG_NO_ACCOUNT = "the team has no live service account with that name"


def create(engine: Engine | Connection, team_id: str, name: str, locked: Locked) -> dict[str, Any]:
    if not NAME_PATTERN.fullmatch(name):
        raise AdminError(AdminCode.INVALID_REQUEST, MSG_BAD_ACCOUNT)
    with transaction(engine) as connection:
        live_team(connection, team_id, locked)
        if _row(connection, team_id, name) is not None:
            raise AdminError(AdminCode.NAME_TAKEN, MSG_TAKEN)
        connection.execute(insert(service_account).values(team=team_id, name=name, created_at=datetime.now(UTC)))
    return {"team": team_id, "name": name, "revoked": False}


def list_in(engine: Engine, team_id: str, locked: Locked) -> list[dict[str, Any]]:
    with engine.connect() as connection:  # a read: no row written for a gateway.yaml team, no lock
        check_live(connection, team_id, locked)
        query = select(service_account).where(service_account.c.team == team_id).order_by(service_account.c.name)
        rows = connection.execute(query).mappings().all()
    return [{"team": team_id, "name": row["name"], "revoked": row["revoked_at"] is not None} for row in rows]


def require_live(connection: Connection, team_id: str, name: str) -> None:
    """Refuse unless ``name`` is a live service account of the team; a key may be bound only to one.

    Call it once the team's row is locked (:func:`live_team` or :func:`lock_team`): the row orders it
    after, or before, any revoke.
    """
    row = _row(connection, team_id, name)
    if row is None or row["revoked_at"] is not None:
        raise AdminError(AdminCode.SERVICE_ACCOUNT_NOT_FOUND, MSG_NO_ACCOUNT)


def revoke(engine: Engine | Connection, team_id: str, name: str, locked: Locked) -> dict[str, Any]:
    """Revoke the account and disable its keys; returns how many keys stopped working."""
    now = datetime.now(UTC)
    with transaction(engine) as connection:
        # Revoking never waits on the team being live: a team gone from gateway.yaml still holds the keys.
        lock_team(connection, team_id)
        require_live(connection, team_id, name)
        mine = (virtual_key.c.team == team_id, virtual_key.c.service_account == name)
        held = update(virtual_key).where(*mine, virtual_key.c.disabled_at.is_(None)).values(disabled_at=now)
        disabled = connection.execute(held).rowcount
        match = (service_account.c.team == team_id, service_account.c.name == name)
        connection.execute(update(service_account).where(*match).values(revoked_at=now))
        bump(connection)
    return {"team": team_id, "name": name, "revoked": True, "keys_disabled": disabled}


def _row(connection: Connection, team_id: str, name: str) -> Any:
    query = select(service_account).where(service_account.c.team == team_id, service_account.c.name == name)
    return connection.execute(query).mappings().one_or_none()
