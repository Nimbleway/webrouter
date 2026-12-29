"""Run a privileged change and record it, or record that it was refused.

The change and its row commit together, so no change lands unrecorded. A refusal rolls the change
back first, and its row is written on its own.

Only the arguments :data:`RECORDED` lists reach a row, so list none that carries a secret. A Gateway key
pasted as one of them is masked, and a refused attempt names only a team or key that exists.
"""

from __future__ import annotations

import inspect
import json
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Any, Concatenate, ParamSpec, TypeVar

from sqlalchemy import Connection, Engine, func, insert, select
from sqlalchemy.exc import SQLAlchemyError

from web_router_gateway.admin.budgets import limit_micros
from web_router_gateway.admin.errors import AdminError
from web_router_gateway.auth.keys import mask
from web_router_gateway.auth.records import key_ranges
from web_router_gateway.storage import GatewayStoreError
from web_router_gateway.storage.models import audit_event, team, virtual_key

DONE = "done"
REFUSALS_PER_HOUR = 100
"""About how many refused attempts one key, or the CLI, leaves in the log per hour. Changes are never capped."""
MSG_NOT_SAVED = "the database failed while saving the change and its audit row ({kind})"

log = logging.getLogger(__name__)
P = ParamSpec("P")
T = TypeVar("T")


@dataclass(frozen=True)
class Actor:
    kind: str
    key_id: str | None = None
    name: str | None = None


CLI = Actor("cli", name="operator")


@dataclass(frozen=True)
class Recorded:
    """Which of an action's arguments its row holds, by parameter name.

    ``target`` may instead name an attribute of the result. For a virtual key, ``key`` names the argument that
    holds its name, and the row holds its id as well.
    """

    team: str | None = None
    target: str | None = None
    key: str | None = None
    delta: tuple[str, ...] = ()


RECORDED: Mapping[str, Recorded] = {
    "team.create": Recorded("team_id"),
    "team.delete": Recorded("team_id"),
    "member.add": Recorded("team_id", "member"),
    "member.remove": Recorded("team_id", "member"),
    "member_credential.issue": Recorded("team", "member", delta=("period", "limit_usd", "max_keys", "days")),
    "member_credential.revoke": Recorded("team", "member"),
    "service_account.create": Recorded("team_id", "name"),
    "service_account.revoke": Recorded("team_id", "name"),
    "key.create": Recorded("team", key="name", delta=("owner", "service_account", "allowed_cidrs", "limits")),
    "key.enable": Recorded("team", key="name"),
    "key.disable": Recorded("team", key="name"),
    "key.budget": Recorded("team", key="name", delta=("period", "limit_usd", "hard")),
    "admin_key.create": Recorded(target="kid", delta=("actor", "recover")),
    "admin_key.revoke": Recorded(target="kid"),
    "credential.write": Recorded(target="credential_id"),
    "timezone.set": Recorded(delta=("zone",)),
}
"""An action missing here is still recorded, with none of its arguments."""
KEY_SWITCH = {True: "key.enable", False: "key.disable"}


def perform(
    engine: Engine,
    actor: Actor,
    action: str,
    operation: Callable[Concatenate[Connection, P], T],
    /,
    *values: P.args,
    **options: P.kwargs,
) -> T:
    """``operation(connection, *values, **options)`` in one transaction with its audit row; returns its result.

    Raises:
        AdminError: the operation refused; nothing changed, and the refusal is recorded.
        GatewayStoreError: the database failed, at the change, its row or their commit.
    """
    spec = RECORDED.get(action, Recorded())
    arguments: Mapping[str, Any] = {}
    try:
        with engine.begin() as connection:
            bound = inspect.signature(operation).bind(connection, *values, **options)
            bound.apply_defaults()
            arguments = bound.arguments
            result = operation(connection, *values, **options)
            team_id = arguments.get(spec.team or "")
            name, kid = _key(connection, spec, team_id, arguments)
            target = name or arguments.get(spec.target or "", getattr(result, spec.target or "", None))
            delta = dict(_new_value(name, arguments[name]) for name in spec.delta if name in arguments)
            _write(connection, actor, action, team_id, target, kid, DONE, delta)
        return result
    except AdminError as refusal:
        _record_refusal(engine, actor, action, spec, arguments, refusal.code.value)
        raise
    except SQLAlchemyError as exc:  # by kind alone: the driver's text quotes the row
        raise GatewayStoreError(MSG_NOT_SAVED.format(kind=type(exc).__name__)) from None


def _record_refusal(
    engine: Engine, actor: Actor, action: str, spec: Recorded, arguments: Mapping[str, Any], code: str
) -> None:
    """Record a refused attempt; if that fails, log it, so the caller still gets the refusal."""
    try:
        with engine.begin() as connection:
            earlier = _recent_refusals(connection, actor)
            if earlier >= REFUSALS_PER_HOUR:
                _warn_of_skips(actor.key_id or actor.kind, datetime.now(UTC).strftime("%Y-%m-%d %H"))
                return
            # No name holds an unprintable character, and binding one can break the pooled connection.
            arguments = {name: value for name, value in arguments.items() if str(value).isprintable()}
            team_id = arguments.get(spec.team or "")
            if team_id not in arguments.get("locked", ()):  # gateway.yaml's teams exist without a row
                team_id = connection.execute(select(team.c.id).where(team.c.id == team_id)).scalar()
            name, kid = _key(connection, spec, team_id, arguments)
            _write(connection, actor, action, team_id, name, kid, code)
    except SQLAlchemyError as exc:
        log.warning("a refused %s (%s) is missing from the audit log: %s", action, code, type(exc).__name__)


@lru_cache  # so one line per actor in each hour, not one per skipped refusal
def _warn_of_skips(who: str, _hour: str) -> None:
    log.warning("%s was refused %d times in an hour; the audit log skips more", who, REFUSALS_PER_HOUR)


def _recent_refusals(connection: Connection, actor: Actor) -> int:
    row = audit_event.c
    mine = (row.actor_key_id == actor.key_id, row.outcome != DONE)
    recent = row.at > datetime.now(UTC) - timedelta(hours=1)
    return int(connection.execute(select(func.count()).select_from(audit_event).where(recent, *mine)).scalar_one())


def _key(
    connection: Connection, spec: Recorded, team_id: str | None, arguments: Mapping[str, Any]
) -> tuple[str | None, str | None]:
    """The name and id of the virtual key the action is about, if the team holds it."""
    name = arguments.get(spec.key or "")
    if name is None:  # a name left out of a refusal: comparing with None would match a key that has no name
        return None, None
    key = virtual_key.c
    named = select(key.alias, key.kid).where(key.team == team_id, key.alias == name)
    found = connection.execute(named).one_or_none()
    return (found.alias, found.kid) if found else (None, None)


def _new_value(name: str, value: Any) -> tuple[str, Any]:
    """Amounts and address ranges as they were saved, not as typed: the text can be any length. Text is masked."""
    if name == "limit_usd":
        return "limit_micros", None if value is None else limit_micros(value)
    if isinstance(value, str):
        return name, mask(value)
    return name, key_ranges(value) if name == "allowed_cidrs" else value


def _write(
    connection: Connection,
    actor: Actor,
    action: str,
    team_id: str | None,
    target: str | None,
    target_key_id: str | None,
    outcome: str,
    delta: Mapping[str, Any] | None = None,
) -> None:
    row = {
        "at": datetime.now(UTC),
        "actor_kind": actor.kind,
        "actor_key_id": actor.key_id,
        "actor_name": actor.name and mask(actor.name),
        "action": action,
        "team": team_id and mask(team_id),
        "target": target and mask(target),
        "target_key_id": target_key_id,
        "delta": json.dumps(delta, default=vars) if delta else None,  # vars: a budget is a dataclass
        "outcome": outcome,
    }
    connection.execute(insert(audit_event).values(**row))
