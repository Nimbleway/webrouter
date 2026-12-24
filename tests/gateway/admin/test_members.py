"""An admin issues and revokes member credentials; what ends with one, with the membership and with the team."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine
from starlette.testclient import TestClient
from tests.gateway.admin.test_teams import admin
from tests.gateway.auth.conftest import bearer

from web_router_gateway.admin import keys, members, teams
from web_router_gateway.admin.app import KEYS
from web_router_gateway.admin.team_routes import TEAMS
from web_router_gateway.auth import AuthCode, Authenticator, AuthError, KeyCache, Plane, Principal

__all__ = ["admin"]

GROWTH = f"{TEAMS}/growth"
ANA = f"{GROWTH}/members/ana/credential"
BUDGET = {"period": "month", "limit_usd": 50}


@pytest.fixture
def member(cache: KeyCache) -> Authenticator:
    return Authenticator(Plane.MEMBER, cache)


@pytest.fixture(autouse=True)
def growth(engine: Engine) -> None:
    """Team ``growth``, whose member is ``ana``."""
    teams.create_team(engine, "growth", ())
    teams.add_member(engine, "growth", "ana", ())


def _issue(admin: TestClient, **body: Any) -> str:
    answer = admin.post(ANA, json={"budget": BUDGET, **body})
    assert answer.status_code == 201, answer.text
    return str(answer.json()["key"])


def _refused(auth: Authenticator, token: str) -> AuthCode:
    with pytest.raises(AuthError) as refusal:
        auth.authenticate(bearer(token))
    return refusal.value.code


def _made_key(engine: Engine, holder: Principal, name: str = "ci") -> None:
    members.create_own(engine, holder, name)


def test_a_credential_is_shown_once_with_its_terms(admin: TestClient, member: Authenticator) -> None:
    answer = admin.post(ANA, json={"max_keys": 3, "budget": BUDGET, "expires_in_days": 7})
    shown = answer.json()
    assert (answer.status_code, answer.headers["cache-control"]) == (201, "no-store")
    ends = datetime.fromisoformat(shown.pop("expires_at"))
    assert abs(ends - datetime.now(UTC) - timedelta(days=7)) < timedelta(minutes=1)
    holder = member.authenticate(bearer(shown.pop("key")))
    budget = {"period": "month", "limit_micros": 50_000_000, "limit_usd": "$50.00"}
    assert shown == {"kid": holder.kid, "team": "growth", "member": "ana", "max_keys": 3, "budget": budget}
    assert (holder.actor, holder.team) == ("ana", "growth")


def test_a_credential_lasts_90_days_and_holds_5_keys_unless_the_admin_says(admin: TestClient) -> None:
    shown = admin.post(ANA, json={"budget": BUDGET}).json()
    lasts = datetime.fromisoformat(shown["expires_at"]) - datetime.now(UTC)
    assert (shown["max_keys"], round(lasts / timedelta(days=1))) == (5, 90)


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"budget": None},
        {"budget": {"period": "month"}},
        {"budget": {**BUDGET, "period": "year"}},
        {"budget": {**BUDGET, "limit_usd": 0}},
        {"budget": {**BUDGET, "hard": False}},
        {"budget": BUDGET, "team": "search"},
        *({"budget": BUDGET, "max_keys": count} for count in (0, 101, True, "3", 1.5)),
        *({"budget": BUDGET, "expires_in_days": days} for days in (0, 366, True, None)),
    ],
)
def test_terms_outside_the_contract_issue_nothing(admin: TestClient, body: dict[str, Any]) -> None:
    answer = admin.post(ANA, json=body)
    assert (answer.status_code, answer.json()["error"]["code"]) == (422, "invalid_request")
    assert admin.delete(ANA).status_code == 404  # there is no credential to revoke


def test_only_a_member_of_a_live_team_is_issued_one(admin: TestClient) -> None:
    for path, status in ((f"{GROWTH}/members/bob/credential", 422), (f"{TEAMS}/none/members/ana/credential", 404)):
        assert admin.post(path, json={"budget": BUDGET}).status_code == status


def test_issuing_again_replaces_the_secret_at_once(admin: TestClient, member: Authenticator, engine: Engine) -> None:
    first = _issue(admin)
    holder = member.authenticate(bearer(first))
    second = _issue(admin)
    with pytest.raises(AuthError) as refusal:  # the old principal, as a cache a moment behind would give it
        _made_key(engine, holder)
    assert refusal.value.code is AuthCode.INVALID_KEY
    assert member.authenticate(bearer(second)).kid != holder.kid


def test_a_revoked_credential_ends_at_once_and_its_keys_keep_working(
    admin: TestClient, member: Authenticator, engine: Engine
) -> None:
    token = _issue(admin)
    holder = member.authenticate(bearer(token))
    _made_key(engine, holder)
    assert admin.delete(ANA).status_code == 204
    for act in (
        lambda: _made_key(engine, holder, "second"),
        lambda: members.list_own(engine, holder, "UTC"),
        lambda: members.disable_own(engine, holder, "ci"),
    ):
        with pytest.raises(AuthError) as refusal:
            act()
        assert refusal.value.code is AuthCode.KEY_DISABLED
    assert keys.find_key(engine, "ci", "growth").enabled
    again = admin.delete(ANA)
    assert (again.status_code, again.json()["error"]["code"]) == (404, "key_not_found")


def test_removing_a_member_ends_their_credential_and_only_the_keys_they_made(
    admin: TestClient, member: Authenticator, engine: Engine, clock: Any
) -> None:
    token = _issue(admin)
    _made_key(engine, member.authenticate(bearer(token)))
    keys.create_key(engine, "admin-made", team="growth", owner="ana")
    teams.add_member(engine, "growth", "bob", ())
    assert admin.delete(f"{GROWTH}/members/ana").json()["members"] == ["bob"]
    clock.now += 60
    assert _refused(member, token) is AuthCode.KEY_DISABLED
    enabled = {name: keys.find_key(engine, name, "growth").enabled for name in ("ci", "admin-made")}
    assert enabled == {"ci": False, "admin-made": True}


def test_a_member_made_key_is_enabled_again_only_while_its_maker_is_in_the_team(
    admin: TestClient, member: Authenticator, engine: Engine
) -> None:
    _made_key(engine, member.authenticate(bearer(_issue(admin))))
    admin.delete(f"{GROWTH}/members/ana")
    enable = f"{KEYS}/ci/enable?team=growth"
    refused = admin.post(enable)
    assert (refused.status_code, refused.json()["error"]["code"]) == (422, "invalid_request")
    assert not keys.find_key(engine, "ci", "growth").enabled
    admin.post(f"{GROWTH}/members", json={"member": "ana"})
    assert admin.post(enable).status_code == 200


def test_deleting_a_team_waits_for_member_made_keys_and_ends_its_credentials(
    admin: TestClient, member: Authenticator, engine: Engine, clock: Any
) -> None:
    token = _issue(admin)
    holder = member.authenticate(bearer(token))
    _made_key(engine, holder)
    assert admin.delete(GROWTH).json()["error"]["code"] == "team_in_use"
    members.disable_own(engine, holder, "ci")
    assert admin.delete(GROWTH).status_code == 204
    clock.now += 60
    assert _refused(member, token) is AuthCode.KEY_DISABLED
