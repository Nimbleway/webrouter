"""The key operations the CLI and the admin REST API share; each returns the JSON view both show.

Inputs are checked before anything is written, so a refused call changes nothing.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, Engine

from web_router_gateway.admin import budgets, keys, service_accounts, teams, views
from web_router_gateway.admin.errors import AdminCode, AdminError
from web_router_gateway.budgets.periods import Period
from web_router_gateway.budgets.zones import budget_timezone, store_timezone
from web_router_gateway.config.schema_policy import check_timezone
from web_router_gateway.storage.engine import transaction

MSG_TIMEZONE_LOCKED = "gateway.yaml sets budgets.timezone, so change it there"
MSG_REPEATED_PERIOD = "a key holds one budget per period: list each period once"
MSG_MAKER_LEFT = "the member who made that key is no longer in the team; add them back to re-enable it"


@dataclass(frozen=True)
class BudgetSpec:
    period: Period
    limit_micros: int
    hard: bool = True


def budget_spec(period: str, limit_usd: str | float, *, hard: bool = True) -> BudgetSpec:
    return BudgetSpec(budgets.check_period(period), budgets.limit_micros(limit_usd), hard)


def create(
    engine: Engine | Connection,
    name: str,
    *,
    owner: str | None = None,
    limits: Sequence[BudgetSpec] = (),
    allowed_cidrs: Sequence[str] = (),
    timezone: str | None = None,
    team: str = keys.DEFAULT_TEAM,
    service_account: str | None = None,
    locked: teams.Locked = (),
) -> tuple[str, dict[str, Any]]:
    """Mint a named key with its budgets: the token, shown once, and the key's usage view.

    One transaction: if any step fails, no key, budget or name is left behind, so a retry can reuse the name.
    """
    if len({spec.period for spec in limits}) != len(limits):  # the second would silently replace the first
        raise AdminError(AdminCode.INVALID_REQUEST, MSG_REPEATED_PERIOD)
    if owner is not None and service_account is not None:  # checked first: neither holder needs looking up
        raise AdminError(AdminCode.INVALID_REQUEST, keys.MSG_OWNER_OR_ACCOUNT)
    with transaction(engine) as connection:
        ranges = keys.check_ranges(allowed_cidrs)
        teams.live_team(connection, team, locked)
        if service_account is not None:
            service_accounts.require_live(connection, team, service_account)
        new = keys.create_key(
            connection, name, team=team, owner=owner, service_account=service_account, allowed_cidrs=ranges
        )
        for spec in limits:
            budgets.write_budget(connection, new.kid, spec.period, spec.limit_micros, hard=spec.hard)
        key = keys.KeyInfo(new.kid, name, team, owner, True, ranges, service_account)
        view = views.usage_view(key, budgets.usage_in(connection, new.kid, timezone=timezone))
    return new.token, view


def set_enabled(
    engine: Engine | Connection, name: str, enabled: bool, team: str = keys.DEFAULT_TEAM, locked: teams.Locked = ()
) -> dict[str, Any]:
    """A key cannot be switched back on once its team is deleted, its service account revoked or its maker removed.

    The team's row stays locked until the key is, so a concurrent change to any of the three waits.
    """
    key = keys.find_key(engine, name, team)

    def can_enable(connection: Connection) -> None:
        teams.live_team(connection, team, locked)
        if key.service_account is not None:
            message = service_accounts.MSG_KEY_ACCOUNT_REVOKED
            service_accounts.require_live(connection, team, key.service_account, message)
        if key.issued_by is not None and not teams.is_member(connection, team, key.issued_by):
            raise AdminError(AdminCode.MEMBER_NOT_FOUND, MSG_MAKER_LEFT)

    return views.key_view(keys.set_enabled(engine, name, enabled, team, can_enable if enabled else None))


def set_budget(
    engine: Engine | Connection,
    name: str,
    period: str,
    limit_usd: str | float | None,
    *,
    hard: bool | None = None,
    timezone: str | None = None,
    team: str = keys.DEFAULT_TEAM,
) -> dict[str, Any]:
    """Set (or, with no limit, remove) the key's budget for ``period``; returns its usage view.

    ``hard=None`` keeps the budget's hard/soft setting.
    """
    checked = budgets.check_period(period)
    micros = None if limit_usd is None else budgets.limit_micros(limit_usd)
    key = keys.find_key(engine, name, team)
    budgets.set_budget(engine, key.kid, checked, micros, hard=hard, timezone=timezone)
    return usage(engine, name, timezone=timezone, team=team)


def usage(
    engine: Engine | Connection, name: str, *, timezone: str | None = None, team: str = keys.DEFAULT_TEAM
) -> dict[str, Any]:
    key = keys.find_key(engine, name, team)
    return views.usage_view(key, budgets.read_usage(engine, key.kid, timezone=timezone))


def timezone_in_use(engine: Engine, configured: str | None) -> str:
    with engine.connect() as connection:
        return budget_timezone(connection, configured)


def set_timezone(engine: Engine | Connection, zone: str, configured: str | None) -> None:
    """Store the zone new budget periods follow; refused when gateway.yaml sets one."""
    if configured is not None:
        raise AdminError(AdminCode.INVALID_REQUEST, MSG_TIMEZONE_LOCKED)
    try:
        check_timezone(zone)
    except ValueError as exc:
        raise AdminError(AdminCode.INVALID_REQUEST, str(exc)) from None
    with transaction(engine) as connection:
        store_timezone(connection, zone)
