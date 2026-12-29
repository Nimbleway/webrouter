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
from web_router_gateway.storage.models.members import member_budget_id

__all__ = ["admin"]

GROWTH = f"{TEAMS}/growth"
ANA = f"{GROWTH}/member-credentials/ana"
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
    members.create_own(engine, str(holder.team), holder.kid, name)


def test_a_credential_is_shown_once_with_its_terms(admin: TestClient, member: Authenticator, engine: Engine) -> None:
    answer = admin.post(ANA, json={"max_keys": 3, "budget": BUDGET, "expires_in_days": 7})
    shown = answer.json()
    assert (answer.status_code, answer.headers["cache-control"]) == (201, "no-store")
    expires_at = shown.pop("expires_at")
    assert abs(datetime.fromisoformat(expires_at) - datetime.now(UTC) - timedelta(days=7)) < timedelta(minutes=1)
    holder = member.authenticate(bearer(shown.pop("key")))
    assert members.list_own(engine, str(holder.team), holder.kid, "UTC")["expires_at"] == expires_at
    budget = {"period": "month", "limit_micros": 50_000_000, "limit_usd": "$50.00"}
    assert shown.pop("budget_id") == member_budget_id("growth", "ana", "month")
    assert shown == {"kid": holder.kid, "team": "growth", "member": "ana", "max_keys": 3, "budget": budget}
    assert (holder.actor, holder.team) == ("ana", "growth")


def test_a_credential_lasts_90_days_and_holds_5_keys_unless_the_admin_says(admin: TestClient) -> None:
    shown = admin.post(ANA, json={"budget": BUDGET}).json()
    lasts = datetime.fromisoformat(shown["expires_at"]) - datetime.now(UTC)
    assert (shown["max_keys"], round(lasts / timedelta(days=1))) == (5, 90)


@pytest.mark.parametrize(
    "body",
    [
        {"budget": None},
        {"budget": {"period": "month"}},
        {"budget": {**BUDGET, "period": "year"}},
        *({"budget": {**BUDGET, "limit_usd": usd}} for usd in (0, "nan", "inf")),
        {"budget": {**BUDGET, "hard": False}},
        {"budget": BUDGET, "team": "search"},
        *({"budget": BUDGET, "max_keys": count} for count in (0, 101, True, 1.5)),
        *({"budget": BUDGET, "expires_in_days": days} for days in (0, 366)),
    ],
)
def test_terms_outside_the_contract_issue_nothing(admin: TestClient, body: dict[str, Any]) -> None:
    answer = admin.post(ANA, json=body)
    assert (answer.status_code, answer.json()["error"]["code"]) == (422, "invalid_request")
    assert admin.delete(ANA).status_code == 404  # there is no credential to revoke


def test_only_a_member_of_a_live_team_is_issued_one(admin: TestClient) -> None:
    for path, issued, revoked in (
        ("growth/member-credentials/bob", "member_not_found", "key_not_found"),
        ("search/member-credentials/ana", "member_not_found", "key_not_found"),  # a gateway.yaml team with no row yet
        ("none/member-credentials/ana", "team_not_found", "team_not_found"),
        ("growth/member-credentials/a%00na", "invalid_request", "invalid_request"),
    ):
        answers = (admin.post(f"{TEAMS}/{path}", json={"budget": BUDGET}), admin.delete(f"{TEAMS}/{path}"))
        assert [answer.json()["error"]["code"] for answer in answers] == [issued, revoked]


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
        lambda: members.list_own(engine, str(holder.team), holder.kid, "UTC"),
        lambda: members.disable_own(engine, "growth", holder.kid, "ci"),
    ):
        with pytest.raises(AuthError) as refusal:
            act()
        assert refusal.value.code is AuthCode.KEY_DISABLED
    assert keys.find_key(engine, "ci", "growth").enabled
    again = admin.delete(ANA)
    assert (again.status_code, again.json()["error"]["code"]) == (404, "key_not_found")


@pytest.mark.parametrize("path", [ANA, f"{GROWTH}/members/ana"])
def test_ending_one_members_access_leaves_a_teammate_and_a_namesake_alone(
    admin: TestClient, member: Authenticator, engine: Engine, path: str
) -> None:
    teams.create_team(engine, "sales", ())
    others = (("growth", "bob"), ("sales", "ana"))
    held = []
    for team, name in others:
        teams.add_member(engine, team, name, ())
        token, _ = members.issue(engine, team, name, period="day", limit_usd="1")
        held.append(member.authenticate(bearer(token)))
        _made_key(engine, held[-1])
        members.disable_own(engine, str(held[-1].team), held[-1].kid, "ci")
        _made_key(engine, held[-1], "kept")
    with pytest.raises(AuthError):  # a credential named with a team it is not of
        members.disable_own(engine, "growth", held[1].kid, "kept")
    _issue(admin)
    assert admin.delete(path).is_success
    for own in held:
        assert [key["name"] for key in members.list_own(engine, str(own.team), own.kid, "UTC")["keys"]] == ["kept"]


def test_a_key_stops_within_seconds_of_its_maker_leaving_or_deleting_it(
    admin: TestClient, member: Authenticator, engine: Engine, cache: KeyCache, clock: Any
) -> None:
    holder, data = member.authenticate(bearer(_issue(admin))), Authenticator(Plane.DATA, cache)
    tokens = {name: members.create_own(engine, "growth", holder.kid, name)[0] for name in ("deleted", "left")}
    admin_made = keys.create_key(engine, "admin-made", team="growth", owner="ana").token
    acts = {
        "deleted": lambda: members.disable_own(engine, "growth", holder.kid, "deleted"),
        "left": lambda: admin.delete(f"{GROWTH}/members/ana"),
    }
    for name, act in acts.items():
        clock.now += 2  # so the cache has seen every earlier change
        data.authenticate(bearer(tokens[name]))
        act()
        clock.now += 2  # past the version check, well within the time a cached key is kept
        assert _refused(data, tokens[name]) is AuthCode.KEY_DISABLED
    data.authenticate(bearer(admin_made))


def test_a_member_made_key_is_enabled_again_only_while_its_maker_is_in_the_team(
    admin: TestClient, member: Authenticator, engine: Engine
) -> None:
    _made_key(engine, member.authenticate(bearer(_issue(admin))))
    admin.delete(f"{GROWTH}/members/ana")
    enable = f"{KEYS}/ci/enable?team=growth"
    refused = admin.post(enable)
    assert (refused.status_code, refused.json()["error"]["code"]) == (404, "member_not_found")
    assert not keys.find_key(engine, "ci", "growth").enabled
    admin.post(f"{GROWTH}/members", json={"member": "ana"})
    assert admin.post(enable).json()["issued_by"] == "ana"


def test_deleting_a_team_waits_for_member_made_keys_and_ends_its_credentials(
    admin: TestClient, member: Authenticator, engine: Engine, clock: Any
) -> None:
    token = _issue(admin)
    holder = member.authenticate(bearer(token))
    _made_key(engine, holder)
    assert admin.delete(GROWTH).json()["error"]["code"] == "team_in_use"
    members.disable_own(engine, "growth", holder.kid, "ci")
    assert admin.delete(GROWTH).status_code == 204
    clock.now += 60
    assert _refused(member, token) is AuthCode.KEY_DISABLED
