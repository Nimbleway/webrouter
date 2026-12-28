"""Service accounts: keys a team owns, revoked with every key they hold, without a restart."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, select
from starlette.testclient import TestClient
from tests.gateway.auth.conftest import Clock, bearer

from web_router_gateway.admin import keys, service_accounts
from web_router_gateway.admin.app import KEYS, build_admin_app
from web_router_gateway.admin.team_routes import TEAMS
from web_router_gateway.auth import Authenticator, AuthError, KeyCache, Plane, create_admin_key
from web_router_gateway.storage.models import team as team_table

ACCOUNTS = f"{TEAMS}/growth/service-accounts"


@pytest.fixture
def admin(engine: Engine, cache: KeyCache) -> Iterator[TestClient]:
    token = create_admin_key(engine, actor="operator").token
    with TestClient(build_admin_app(engine, cache), headers={"Authorization": bearer(token)}) as client:
        client.post(TEAMS, json={"id": "growth"})
        assert client.post(ACCOUNTS, json={"name": "ci-bot"}).status_code == 201
        yield client


def _key(admin: TestClient, name: str, **body: str) -> str:
    created = admin.post(KEYS, json={"name": name, "team": "growth", **body})
    assert created.status_code == 201, created.text
    return str(created.json()["key"])


def test_revoking_an_account_stops_its_keys_within_a_second(admin: TestClient, cache: KeyCache, clock: Clock) -> None:
    bot, person = _key(admin, "deploy", service_account="ci-bot"), _key(admin, "ana-laptop", owner="ana")
    _key(admin, "old-deploy", service_account="ci-bot")
    admin.post(f"{KEYS}/old-deploy/disable", params={"team": "growth"})  # already off: not counted again
    auth = Authenticator(Plane.DATA, cache)
    auth.authenticate(bearer(bot))
    clock.now += 1
    auth.authenticate(bearer(bot))  # the cache has seen every write so far: only the revoke can make it look again
    revoked = admin.post(f"{ACCOUNTS}/ci-bot/revoke").json()
    assert revoked == {"team": "growth", "name": "ci-bot", "revoked": True, "keys_disabled": 1}
    clock.now += 1  # the next version check: no restart, no call into this cache
    with pytest.raises(AuthError):
        auth.authenticate(bearer(bot))
    assert auth.authenticate(bearer(person)).team == "growth"


def test_a_revoked_account_keeps_its_keys_off_and_takes_no_new_ones(admin: TestClient) -> None:
    _key(admin, "deploy", service_account="ci-bot")
    admin.post(f"{ACCOUNTS}/ci-bot/revoke")
    enable = admin.post(f"{KEYS}/deploy/enable", params={"team": "growth"}).json()["error"]
    assert (enable["code"], enable["message"]) == (
        "service_account_not_found",
        service_accounts.MSG_KEY_ACCOUNT_REVOKED,
    )
    new = admin.post(KEYS, json={"name": "other", "team": "growth", "service_account": "ci-bot"})
    assert new.json()["error"]["code"] == "service_account_not_found"
    assert admin.post(f"{ACCOUNTS}/ci-bot/revoke").status_code == 404
    again = admin.post(ACCOUNTS, json={"name": "ci-bot"})
    assert again.json()["error"]["code"] == "name_taken"


def test_a_disabled_key_of_a_live_account_can_be_enabled_again(admin: TestClient, cache: KeyCache) -> None:
    bot = _key(admin, "deploy", service_account="ci-bot")
    admin.post(f"{KEYS}/deploy/disable", params={"team": "growth"})
    enabled = admin.post(f"{KEYS}/deploy/enable", params={"team": "growth"})
    assert (enabled.status_code, enabled.json()["enabled"]) == (200, True)
    assert Authenticator(Plane.DATA, cache).authenticate(bearer(bot)).team == "growth"


def test_an_account_is_listed_under_its_own_team_only(admin: TestClient) -> None:
    assert admin.get(ACCOUNTS).json()["items"] == [{"team": "growth", "name": "ci-bot", "revoked": False}]
    assert admin.get(f"{TEAMS}/default/service-accounts").json()["items"] == []


def test_an_account_needs_a_live_team(admin: TestClient) -> None:
    def make_in(team: str) -> object:
        return admin.post(f"{TEAMS}/{team}/service-accounts", json={"name": "other"}).json()["error"]["code"]

    assert make_in("nobody") == "team_not_found"
    assert admin.post(f"{TEAMS}/nobody/service-accounts/ci-bot/revoke").json()["error"]["code"] == "team_not_found"
    admin.post(f"{ACCOUNTS}/ci-bot/revoke")
    admin.delete(f"{TEAMS}/growth")
    assert make_in("growth") == "team_not_found"


def test_a_key_binds_only_to_an_account_of_its_own_team(admin: TestClient) -> None:
    other = admin.post(KEYS, json={"name": "deploy", "service_account": "ci-bot"})  # the default team
    assert other.status_code == 404 and other.json()["error"]["code"] == "service_account_not_found"


def test_a_key_has_an_owner_or_an_account_not_both(admin: TestClient) -> None:
    both = admin.post(KEYS, json={"name": "x", "team": "growth", "owner": "ana", "service_account": "nobody"})
    error = both.json()["error"]  # refused before the unknown account is looked up
    assert (error["code"], error["message"]) == ("invalid_request", keys.MSG_OWNER_OR_ACCOUNT)


def test_a_revoke_covers_one_teams_account(admin: TestClient, cache: KeyCache, clock: Clock) -> None:
    admin.post(TEAMS, json={"id": "ml"})
    admin.post(f"{TEAMS}/ml/service-accounts", json={"name": "ci-bot"})
    theirs = admin.post(KEYS, json={"name": "deploy", "team": "ml", "service_account": "ci-bot"}).json()["key"]
    _key(admin, "deploy", service_account="ci-bot")
    assert admin.post(f"{ACCOUNTS}/ci-bot/revoke").json()["keys_disabled"] == 1
    clock.now += 1
    assert Authenticator(Plane.DATA, cache).authenticate(bearer(theirs)).team == "ml"
    assert admin.get(f"{TEAMS}/ml/service-accounts").json()["items"][0]["revoked"] is False


def test_a_team_with_a_live_account_cannot_be_deleted(admin: TestClient) -> None:
    assert admin.delete(f"{TEAMS}/growth").json()["error"]["code"] == "team_in_use"
    admin.post(f"{ACCOUNTS}/ci-bot/revoke")
    assert admin.delete(f"{TEAMS}/growth").status_code == 204


def test_listing_a_gateway_yaml_teams_accounts_writes_no_row(engine: Engine, cache: KeyCache) -> None:
    token = create_admin_key(engine, actor="operator").token
    app = build_admin_app(engine, cache, locked_teams=frozenset({"search"}))
    with TestClient(app, headers={"Authorization": bearer(token)}) as client:
        assert client.get(f"{TEAMS}/search/service-accounts").json()["items"] == []
        assert client.get(f"{TEAMS}/nobody/service-accounts").status_code == 404
    with engine.connect() as connection:
        assert connection.execute(select(team_table.c.id).where(team_table.c.id == "search")).first() is None
    assert service_accounts.create(engine, "search", "bot", {"search"})["name"] == "bot"  # its first write adds the row


def test_a_key_holder_the_database_cannot_store_is_refused(admin: TestClient) -> None:
    refused = [
        admin.post(KEYS, content=b'{"name": "deploy", "team": "growth", "service_account": "\\ud800"}'),
        admin.post(KEYS, json={"name": "deploy", "team": "growth", "owner": "a\x00na"}),
    ]
    assert [answer.json()["error"]["code"] for answer in refused] == ["invalid_request"] * len(refused)


def test_a_bad_account_name_is_refused_as_an_account_name(admin: TestClient) -> None:
    refused = admin.post(ACCOUNTS, json={"name": "CI Bot"})
    error = refused.json()["error"]
    assert (refused.status_code, error["code"], error["message"]) == (
        422,
        "invalid_request",
        service_accounts.MSG_BAD_ACCOUNT,
    )
