"""The admin REST API on the admin listener: wra_ keys only, the secret in the create response alone."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from sqlalchemy import Engine
from starlette.testclient import TestClient
from tests.gateway.auth.conftest import bearer

from web_router_gateway.admin import budgets
from web_router_gateway.admin.app import KEYS, MAX_BODY_BYTES, build_admin_app
from web_router_gateway.auth import KeyCache, Plane, create_admin_key, parse
from web_router_gateway.auth.records import MAX_KEY_RANGES, load
from web_router_gateway.budgets import key_windows


@pytest.fixture
def admin(engine: Engine, cache: KeyCache) -> Iterator[TestClient]:
    token = create_admin_key(engine, actor="operator").token
    with TestClient(build_admin_app(engine, cache), headers={"Authorization": bearer(token)}) as client:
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


def test_a_key_created_with_ranges_keeps_and_shows_them(engine: Engine, admin: TestClient) -> None:
    created = admin.post(KEYS, json={"name": "ci-bot", "allowed_cidrs": ["10.1.2.3", "10.0.0.0/8", "10.1.2.3/32"]})
    assert created.status_code == 201 and created.json()["allowed_cidrs"] == ["10.1.2.3/32", "10.0.0.0/8"]
    assert admin.get(f"{KEYS}/ci-bot/usage").json()["allowed_cidrs"] == ["10.1.2.3/32", "10.0.0.0/8"]
    with engine.connect() as connection:
        record = load(connection, Plane.DATA, parse(created.json()["key"]).kid)
    assert record is not None and record.allowed_cidrs == ("10.1.2.3/32", "10.0.0.0/8")
    assert admin.post(KEYS, json={"name": "any"}).json()["allowed_cidrs"] == []


def test_a_put_without_hard_keeps_the_setting(engine: Engine, admin: TestClient) -> None:
    body = {"name": "ci", "budgets": [{"period": "day", "limit_usd": 5, "hard": False}]}
    with engine.connect() as connection:
        key_windows.open_windows(connection, parse(admin.post(KEYS, json=body).json()["key"]).kid)
    kept = admin.put(f"{KEYS}/ci/budgets/day", json={"limit_usd": 200}).json()["budgets"][0]
    assert (kept["hard"], kept["window_hard"]) == (False, False)
    switched = admin.put(f"{KEYS}/ci/budgets/day", json={"limit_usd": 200, "hard": True}).json()["budgets"][0]
    assert (switched["hard"], switched["window_hard"]) == (True, True)


def test_the_admin_app_switches_the_window_open_in_its_time_zone(engine: Engine, cache: KeyCache) -> None:
    token = create_admin_key(engine, actor="operator").token
    app = build_admin_app(engine, cache, timezone="Asia/Tokyo")
    with TestClient(app, headers={"Authorization": bearer(token)}) as tokyo:
        key = parse(tokyo.post(KEYS, json={"name": "ci", "budgets": [{"period": "day", "limit_usd": 5}]}).json()["key"])
        with engine.connect() as connection:
            key_windows.open_windows(connection, key.kid, timezone="Asia/Tokyo")
        tokyo.put(f"{KEYS}/ci/budgets/day", json={"limit_usd": 5, "hard": False})
        view = tokyo.get(f"{KEYS}/ci/usage").json()["budgets"][0]
    assert (view["window_open"], view["window_hard"]) == (True, False)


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
        {"name": "ci-bot", "allowed_cidrs": "10.0.0.0/8"},
        {"name": "ci-bot", "budget": [{"period": "day", "limit_usd": 5}]},
        {"name": "ci-bot", "budgets": [{"period": "day", "limit_usd": 5, "hrad": False}]},
        {"name": "ci-bot", "budgets": [{"period": "day", "limit_usd": 5}, {"period": "day", "limit_usd": 500}]},
        {"name": "ci-bot", "allowed_cidrs": ["not-a-range"]},
        {"name": "ci-bot", "allowed_cidrs": ["0.0.0.0/0"]},
        {"name": "ci-bot", "allowed_cidrs": [f"10.0.{i}.0/24" for i in range(MAX_KEY_RANGES + 1)]},
    ],
)
def test_a_bad_create_body_is_422_and_creates_nothing(admin: TestClient, body: object) -> None:
    refused = admin.post(KEYS, json=body)
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "invalid_request"
    assert admin.get(f"{KEYS}/ci-bot/usage").status_code == 404


def test_a_body_that_is_not_json_is_422(admin: TestClient) -> None:
    refused = admin.post(KEYS, content=b"\xff not json")
    assert refused.status_code == 422


def test_a_body_without_a_length_is_refused_at_the_limit(admin: TestClient) -> None:
    def chunks() -> Iterator[bytes]:  # streamed, so no Content-Length is sent
        yield b'{"name": "ci-bot", "owner": "'
        yield from (b"x" * 1024 for _ in range(MAX_BODY_BYTES // 1024 + 1))
        yield b'"}'

    refused = admin.post(KEYS, content=chunks())
    assert refused.status_code == 413 and refused.json()["error"]["code"] == "body_too_large"
    assert admin.get(f"{KEYS}/ci-bot/usage").status_code == 404


@pytest.mark.parametrize(("method", "path"), [("POST", KEYS), ("PUT", f"{KEYS}/ci-bot/budgets/day")])
def test_a_body_nested_too_deep_to_parse_is_422_without_echoing_it(admin: TestClient, method: str, path: str) -> None:
    admin.post(KEYS, json={"name": "ci-bot"})
    refused = admin.request(method, path, content=b"[" * 30_000)
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "invalid_request"
    assert "[[" not in refused.text


@pytest.mark.parametrize(
    "body", [{"limit_usd": None}, {"limit_usd": 5, "hard": 1}, {"limit_usd": "0"}, {"limit_usd": 5, "soft": True}]
)
def test_a_bad_budget_body_is_422(admin: TestClient, body: object) -> None:
    admin.post(KEYS, json={"name": "ci-bot"})
    assert admin.put(f"{KEYS}/ci-bot/budgets/day", json=body).status_code == 422
    assert admin.get(f"{KEYS}/ci-bot/usage").json()["budgets"] == []


def test_an_unknown_field_is_refused_without_repeating_its_name(admin: TestClient) -> None:
    refused = admin.post(KEYS, json={"name": "ci-bot", "wrk_pasted-secret": 1}).json()["error"]
    assert "wrk_pasted-secret" not in refused["message"] and "allowed_cidrs" in refused["message"]


@pytest.mark.parametrize("entry", ["wrk_pasted-secret", "wrk_pasted-secret/0"])
def test_a_bad_range_is_refused_without_repeating_it(admin: TestClient, entry: str) -> None:
    refused = admin.post(KEYS, json={"name": "ci-bot", "allowed_cidrs": [entry]})
    assert refused.status_code == 422 and "wrk_pasted" not in refused.text


def test_too_many_ranges_says_how_many_a_key_holds(admin: TestClient) -> None:
    many = [f"10.0.{i}.0/24" for i in range(MAX_KEY_RANGES + 1)]
    refused = admin.post(KEYS, json={"name": "ci-bot", "allowed_cidrs": many}).json()["error"]
    assert refused["message"] == f"a key holds at most {MAX_KEY_RANGES} address ranges"


def test_an_admin_refusal_carries_its_request_id_in_the_header(admin: TestClient) -> None:
    refused = admin.get(f"{KEYS}/nope/usage")
    assert refused.status_code == 404
    assert refused.headers["x-webrouter-request-id"] == refused.json()["error"]["request_id"]


def test_unknown_and_taken_names(admin: TestClient) -> None:
    admin.post(KEYS, json={"name": "pasted-secret"})
    taken = admin.post(KEYS, json={"name": "pasted-secret"})
    assert taken.status_code == 409 and taken.json()["error"]["code"] == "name_taken" and "pasted" not in taken.text
    for method, path in (("GET", "/nope/usage"), ("POST", "/nope/disable"), ("DELETE", "/nope/budgets/day")):
        missing = admin.request(method, KEYS + path)
        assert missing.status_code == 404 and missing.json()["error"]["code"] == "key_not_found"


@pytest.mark.parametrize("step", ["write_budget", "usage_in"])
def test_a_create_that_fails_at_any_step_leaves_no_key_and_frees_the_name(
    admin: TestClient, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    def broken(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("database went away")

    monkeypatch.setattr(budgets, step, broken)
    with pytest.raises(RuntimeError):
        admin.post(KEYS, json={"name": "ci-bot", "budgets": [{"period": "day", "limit_usd": 5}]})
    monkeypatch.undo()
    assert admin.get(f"{KEYS}/ci-bot/usage").status_code == 404
    assert admin.post(KEYS, json={"name": "ci-bot"}).status_code == 201


def test_a_body_over_the_limit_is_413_and_creates_nothing(admin: TestClient) -> None:
    padding = "x" * MAX_BODY_BYTES
    refused = admin.post(KEYS, content=f'{{"name": "ci-bot", "owner": "{padding}"}}'.encode())
    assert refused.status_code == 413 and refused.json()["error"]["code"] == "body_too_large"
    assert admin.get(f"{KEYS}/ci-bot/usage").status_code == 404
    at_limit = b'{"name": "ci-bot"}'.ljust(MAX_BODY_BYTES)  # JSON allows trailing whitespace
    assert admin.post(KEYS, content=at_limit).status_code == 201
