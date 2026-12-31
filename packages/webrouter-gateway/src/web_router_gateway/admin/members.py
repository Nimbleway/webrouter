"""Member credentials: an admin issues or revokes one, and its holder manages their own virtual keys with it.

A membership holds one credential; issuing another replaces it at once. The keys a member makes share one hard
budget and count against ``max_keys`` while enabled; a day's new keys have a limit of their own. Issuing, revoking
and making a key lock the team's row first and then check what they rely on, so a concurrent removal, revocation or
reissue is never missed.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Connection, Engine, RowMapping, func, insert, select, update

from web_router_gateway.admin import budgets, keys, operations, teams, views
from web_router_gateway.admin.errors import AdminCode, AdminError
from web_router_gateway.auth import AuthCode, AuthError, Plane, generate
from web_router_gateway.auth.records import bump, utc
from web_router_gateway.budgets.windows import current_window
from web_router_gateway.budgets.zones import budget_timezone
from web_router_gateway.storage.engine import transaction
from web_router_gateway.storage.models import budget_windows, member_key, virtual_key
from web_router_gateway.storage.models.members import member_budget_id

DEFAULT_KEYS, MAX_KEYS = 5, 100
MAX_NEW_KEYS = 100  # that one member makes in a team in any 24 hours, disabled ones included
DEFAULT_DAYS, MAX_DAYS = 90, 365
MSG_BAD_KEYS = f"max_keys is a whole number from 1 to {MAX_KEYS}"
MSG_BAD_DAYS = f"expires_in_days is a whole number from 1 to {MAX_DAYS}"
MSG_NO_CREDENTIAL = "that member holds no credential"
MSG_KEY_LIMIT = "you hold as many enabled keys as your credential allows; delete one first"
MSG_DAY_LIMIT = f"you can make at most {MAX_NEW_KEYS} keys in 24 hours, disabled ones included; try again later"
MSG_NO_OWN_KEY = "you hold no enabled key with that name"


def issue(
    engine: Engine | Connection,
    team: str,
    member: str,
    *,
    period: str,
    limit_usd: str,
    max_keys: int = DEFAULT_KEYS,
    days: int = DEFAULT_DAYS,
    locked: teams.Locked = (),
) -> tuple[str, dict[str, Any]]:
    """Give ``member`` a new credential in place of any they had: the token, shown once, and its terms.

    What their keys already spent this period still counts, and an open window keeps its limit until it ends. A
    lifetime window never ends, so a new lifetime limit applies to it at once.
    """
    if not 1 <= max_keys <= MAX_KEYS:
        raise AdminError(AdminCode.INVALID_REQUEST, MSG_BAD_KEYS)
    if not 1 <= days <= MAX_DAYS:
        raise AdminError(AdminCode.INVALID_REQUEST, MSG_BAD_DAYS)
    terms = operations.budget_spec(period, limit_usd)
    new, now = generate(Plane.MEMBER), datetime.now(UTC)
    expires = now + timedelta(days=days)
    row = {"kid": new.kid, "secret_hash": new.secret_hash, "max_keys": max_keys, "period": terms.period}
    row |= {"limit_micros": terms.limit_micros, "expires_at": expires, "created_at": now, "revoked_at": None}
    with transaction(engine) as connection:
        teams.live_team(connection, team, locked)
        if not teams.is_member(connection, team, member):
            raise AdminError(AdminCode.MEMBER_NOT_FOUND, teams.MSG_NO_MEMBER)
        held = (member_key.c.team == team, member_key.c.member == member)
        if not connection.execute(update(member_key).where(*held).values(**row)).rowcount:
            connection.execute(insert(member_key).values(team=team, member=member, **row))
        if terms.period == "lifetime":
            window = budget_windows.c.budget_id == member_budget_id(team, member, terms.period)
            connection.execute(update(budget_windows).where(window).values(limit_micros=terms.limit_micros))
        bump(connection)  # the replaced credential leaves the key caches
    budget = {"period": terms.period, "limit_micros": terms.limit_micros, "limit_usd": views.usd(terms.limit_micros)}
    shown = {"kid": new.kid, "team": team, "member": member, "max_keys": max_keys, "budget": budget}
    shown["budget_id"] = member_budget_id(team, member, terms.period)  # what a budget alert calls this budget
    return new.token, {**shown, "expires_at": expires.isoformat()}


def revoke(engine: Engine | Connection, team: str, member: str, locked: teams.Locked) -> None:
    """Revoke the member's credential for good; the keys they made keep working."""
    with transaction(engine) as connection:
        teams.live_team(connection, team, locked)
        if not teams.revoke_credentials(connection, member_key.c.team == team, member_key.c.member == member):
            raise AdminError(AdminCode.KEY_NOT_FOUND, MSG_NO_CREDENTIAL)
        bump(connection)


def create_own(engine: Engine | Connection, team: str, kid: str, name: str) -> tuple[str, dict[str, Any]]:
    """Make a virtual key for the holder of the team's credential ``kid``: the token, shown once, and the key."""
    with transaction(engine) as connection:
        teams.live_team(connection, team, ())  # gateway.yaml's too: its row is live since the member was added
        held = _credential(connection, team, kid)
        member = held["member"]
        made = (virtual_key.c.team == team, virtual_key.c.issued_by == member)
        lately = virtual_key.c.created_at > datetime.now(UTC) - timedelta(days=1)
        if connection.execute(select(func.count()).where(*made, lately)).scalar_one() >= MAX_NEW_KEYS:
            raise AdminError(AdminCode.KEY_LIMIT_REACHED, MSG_DAY_LIMIT)  # first: deleting a key would not help
        enabled = select(func.count()).select_from(virtual_key).where(*teams.member_keys(team, member))
        if connection.execute(enabled).scalar_one() >= held["max_keys"]:
            raise AdminError(AdminCode.KEY_LIMIT_REACHED, MSG_KEY_LIMIT)
        new = keys.create_key(connection, name, team=team, owner=member, issued_by=member)
    return new.token, {"kid": new.kid, "name": name}


def list_own(engine: Engine, team: str, kid: str, timezone: str | None) -> dict[str, Any]:
    """The holder's enabled keys, the credential's terms and what their keys spent of the shared budget."""
    with engine.connect() as connection:
        held = _credential(connection, team, kid)
        found = select(virtual_key.c.kid, virtual_key.c.alias).where(*teams.member_keys(team, held["member"]))
        own = [{"kid": row.kid, "name": row.alias} for row in connection.execute(found.order_by(virtual_key.c.alias))]
        budget = member_budget_id(held["team"], held["member"], held["period"])
        zone = budget_timezone(connection, timezone)
        current = current_window(connection, budget, held["period"], datetime.now(UTC), zone)
        spent = budgets.usage_of({**held, "hard": True}, *current)
    expires = utc(held["expires_at"])
    terms = {"max_keys": held["max_keys"], "expires_at": expires and expires.astimezone(UTC).isoformat()}
    return {"keys": own, **terms, "budget": views.budget_view(spent)}


def disable_own(engine: Engine | Connection, team: str, kid: str, name: str) -> None:
    """Disable one of the holder's enabled keys; they cannot switch it back on."""
    with transaction(engine) as connection:
        held = _credential(connection, team, kid)
        keys.check_name(name)
        found = update(virtual_key).where(*teams.member_keys(team, held["member"]), virtual_key.c.alias == name)
        if not connection.execute(found.values(disabled_at=datetime.now(UTC))).rowcount:
            raise AdminError(AdminCode.KEY_NOT_FOUND, MSG_NO_OWN_KEY)
        bump(connection)


def _credential(connection: Connection, team: str, kid: str) -> RowMapping:
    """The credential's row as it stands now: the key cache may still hold a replaced or revoked one.

    The row stays locked, so a revocation or reissue waits for the caller. A
    transaction that also locks a key takes this row first.
    """
    found = select(member_key).where(member_key.c.kid == kid, member_key.c.team == team).with_for_update(read=True)
    row = connection.execute(found).mappings().one_or_none()
    if row is None:  # replaced by a newer one
        raise AuthError(AuthCode.INVALID_KEY)
    if row["revoked_at"] is not None:
        raise AuthError(AuthCode.KEY_DISABLED)
    expires = utc(row["expires_at"])
    if expires is not None and datetime.now(UTC) >= expires:
        raise AuthError(AuthCode.KEY_EXPIRED)
    return row
