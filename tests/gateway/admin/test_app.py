"""The admin REST API on the admin listener: wra_ keys only, the secret in the create response alone."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from sqlalchemy import Engine
from starlette.testclient import TestClient
from tests.gateway.auth.conftest import bearer

from web_router_gateway.admin import budgets
from web_router_gateway.admin.app import KEYS
from web_router_gateway.auth import KeyCache, Plane, create_admin_key, create_virtual_key, parse
from web_router_gateway.listeners import admin_listener


@pytest.fixture
def admin(engine: Engine, cache: KeyCache) -> Iterator[TestClient]:
    token = create_admin_key(engine, actor="operator").token
    with TestClient(admin_listener(engine, cache), headers={"Authorization": bearer(token)}) as client:
        yield client


def test_create_returns_the_key_once_and_usage_never_does(admin: TestClient) -> None:
    budgets = [{"period": "day", "limit_usd": 5}]
    created = admin.post(KEYS, json={"name": "ci-bot", "owner": "ops", "budgets": budgets})
    assert created.status_code == 201
    body = created.json()
    key = parse(body["key"])
    assert key is not None and key.plane is Plane.DATA and body["kid"] == key.kid
    assert body["budgets"][0] | {"period": "day", "limit_usd": "$5.00", "hard": True} == body["budgets"][0]
    usage = admin.get(f"{KEYS}/ci-bot/usage")
    assert usage.status_code == 200 and "key" not in usage.json() and key.secret not in usage.text


def test_disable_enable_and_budget_routes(admin: TestClient) -> None:
    admin.post(KEYS, json={"name": "ci-bot"})
    assert admin.post(f"{KEYS}/ci-bot/disable").json()["enabled"] is False
    assert admin.post(f"{KEYS}/ci-bot/enable").json()["enabled"] is True
    put = admin.put(f"{KEYS}/ci-bot/budgets/week", json={"limit_usd": "12.50", "hard": False})
    assert put.status_code == 200
    assert [(b["period"], b["limit_usd"], b["hard"]) for b in put.json()["budgets"]] == [("week", "$12.50", False)]
    assert admin.delete(f"{KEYS}/ci-bot/budgets/week").json()["budgets"] == []


@pytest.mark.parametrize(
    "body",
    [
        [],
        {"name": 7},
        {"name": "ci-bot", "owner": 3},
        {"name": "ci-bot", "budgets": {}},
        {"name": "ci-bot", "budgets": ["day"]},
        {"name": "ci-bot", "budgets": [{"period": "day", "limit_usd": True}]},
        {"name": "ci-bot", "budgets": [{"period": "day", "limit_usd": 5, "hard": "yes"}]},
        {"name": "ci-bot", "budgets": [{"period": "year", "limit_usd": 5}]},
        {"name": "ci-bot", "budgets": [{"period": "day", "limit_usd": -1}]},
        {"name": "Not A Name"},
        {"name": "ci-bot", "owner": "o" * 129},
        {"name": "ci-bot", "budgets": [{"period": "day", "limit_usd": "1e20"}]},
    ],
)
def test_a_bad_create_body_is_422_and_creates_nothing(admin: TestClient, body: object) -> None:
    refused = admin.post(KEYS, json=body)
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "invalid_request"
    assert admin.get(f"{KEYS}/ci-bot/usage").status_code == 404


def test_a_body_that_is_not_json_is_422(admin: TestClient) -> None:
    refused = admin.post(KEYS, content=b"\xff not json")
    assert refused.status_code == 422


@pytest.mark.parametrize("body", [{"limit_usd": None}, {"limit_usd": 5, "hard": 1}, {"limit_usd": "0"}])
def test_a_bad_budget_body_is_422(admin: TestClient, body: object) -> None:
    admin.post(KEYS, json={"name": "ci-bot"})
    assert admin.put(f"{KEYS}/ci-bot/budgets/day", json=body).status_code == 422


def test_unknown_and_taken_names(admin: TestClient) -> None:
    admin.post(KEYS, json={"name": "ci-bot"})
    taken = admin.post(KEYS, json={"name": "ci-bot"})
    assert taken.status_code == 409 and taken.json()["error"]["code"] == "name_taken"
    for method, path in (("GET", "/nope/usage"), ("POST", "/nope/disable"), ("DELETE", "/nope/budgets/day")):
        missing = admin.request(method, KEYS + path)
        assert missing.status_code == 404 and missing.json()["error"]["code"] == "key_not_found"


def test_only_admin_keys_open_the_admin_listener(engine: Engine, cache: KeyCache) -> None:
    data_token = create_virtual_key(engine, team="default").token
    client = TestClient(admin_listener(engine, cache))
    for headers in ({}, {"Authorization": bearer(data_token)}, {"Authorization": "Bearer wra_nonsense"}):
        refused = client.post(KEYS, json={"name": "ci-bot"}, headers=headers)
        assert refused.status_code == 401 and refused.json()["error"]["code"] == "invalid_key"
    assert client.get(f"{KEYS}/ci-bot/usage", headers={"Authorization": bearer(data_token)}).status_code == 401


def test_a_create_whose_budget_write_fails_leaves_no_key(admin: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("database went away")

    monkeypatch.setattr(budgets, "set_budget", broken)
    with pytest.raises(RuntimeError):
        admin.post(KEYS, json={"name": "ci-bot", "budgets": [{"period": "day", "limit_usd": 5}]})
    assert admin.get(f"{KEYS}/ci-bot/usage").status_code == 404
    assert admin.post(KEYS, json={"name": "ci-bot"}).status_code == 201
