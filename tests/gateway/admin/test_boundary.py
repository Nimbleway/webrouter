"""The admin app checks the ``wra_`` key at its own boundary, so no mount can open it to other identities."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine
from starlette.routing import Mount
from starlette.testclient import TestClient
from starlette.types import ASGIApp, Receive, Scope, Send
from tests.gateway.auth.conftest import bearer

from web_router_gateway.admin.app import KEYS, build_admin_app
from web_router_gateway.auth import KeyCache, Plane, create_admin_key, create_virtual_key, set_off
from web_router_gateway.listeners import data_listener

USAGE = f"{KEYS}/ci-bot/usage"


def _denied_headers(engine: Engine) -> dict[str, list[tuple[str, str]]]:
    revoked = create_admin_key(engine, actor="gone")
    set_off(engine, Plane.ADMIN, revoked.kid, True)
    expired = create_admin_key(engine, actor="old", expires_at=datetime.now(UTC) - timedelta(minutes=1))
    usable = create_admin_key(engine, actor="ops").token
    return {
        "missing": [],
        "data key": [("authorization", bearer(create_virtual_key(engine, team="default").token))],
        "revoked admin key": [("authorization", bearer(revoked.token))],
        "expired admin key": [("authorization", bearer(expired.token))],
        "malformed": [("authorization", "Bearer wra_nonsense")],
        "not bearer": [("authorization", usable)],
        "two headers": [("authorization", bearer(usable)), ("authorization", bearer(usable))],
    }


DENIED = ["missing", "data key", "revoked admin key", "expired admin key", "malformed", "not bearer", "two headers"]


@pytest.mark.parametrize("who", DENIED)
def test_the_admin_app_refuses_every_identity_but_a_usable_admin_key(engine: Engine, cache: KeyCache, who: str) -> None:
    headers = _denied_headers(engine)[who]
    client = TestClient(build_admin_app(engine, cache))
    for method, path in (("POST", KEYS), ("GET", USAGE), ("POST", f"{KEYS}/ci-bot/disable")):
        refused = client.request(method, path, headers=headers, json={"name": "ci-bot"})
        assert refused.status_code == 401, (who, method, path)
    assert client.get("/healthz", headers=headers).status_code == 401  # no open path past the boundary


def test_a_usable_admin_key_passes_the_boundary(engine: Engine, cache: KeyCache) -> None:
    client = TestClient(build_admin_app(engine, cache))
    token = create_admin_key(engine, actor="ops").token
    created = client.post(KEYS, json={"name": "ci-bot"}, headers={"Authorization": bearer(token)})
    assert created.status_code == 201
    assert client.get(USAGE, headers={"Authorization": bearer(token)}).status_code == 200


def test_an_admin_app_hidden_from_the_build_check_still_refuses_data_keys(engine: Engine, cache: KeyCache) -> None:
    admin = build_admin_app(engine, cache)

    async def opaque(scope: Scope, receive: Receive, send: Send) -> None:  # neither .routes nor .app
        await admin(scope, receive, send)

    wrapped: ASGIApp = opaque
    client = TestClient(data_listener(cache, [Mount("/api", app=wrapped)]))
    data_token = create_virtual_key(engine, team="default").token
    admin_token = create_admin_key(engine, actor="ops").token
    for token in (data_token, admin_token):
        for method, path in (("POST", KEYS), ("GET", USAGE)):
            response = client.request(method, "/api" + path, headers={"Authorization": bearer(token)}, json={})
            assert response.status_code == 401, (token[:4], method, path)
