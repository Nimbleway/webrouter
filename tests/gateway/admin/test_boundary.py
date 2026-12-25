"""The admin app checks the ``wra_`` key at its own boundary, so no mount can open it to other identities."""

from __future__ import annotations

import pytest
from sqlalchemy import Engine
from starlette.applications import Starlette
from starlette.routing import Mount
from starlette.testclient import TestClient
from tests.gateway.auth.conftest import bearer

from web_router_gateway.admin import members, teams
from web_router_gateway.admin.app import KEYS, build_admin_app
from web_router_gateway.auth import KeyCache, create_admin_key, create_virtual_key

USAGE = f"{KEYS}/ci-bot/usage"


# Revoked, expired, malformed, non-Bearer and doubled headers are the shared key check's own tests; these
# two show the admin app runs that check for the admin plane.
@pytest.mark.parametrize("who", ["missing", "data key", "member credential"])
def test_the_admin_app_refuses_every_identity_but_a_usable_admin_key(engine: Engine, cache: KeyCache, who: str) -> None:
    teams.add_member(engine, "default", "ana", ())
    tokens = {
        "data key": create_virtual_key(engine, team="default").token,
        "member credential": members.issue(engine, "default", "ana", period="day", limit_usd="1")[0],
    }
    headers = [("authorization", bearer(tokens[who]))] if who in tokens else []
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


def test_the_admin_app_mounted_in_another_app_still_refuses_data_keys(engine: Engine, cache: KeyCache) -> None:
    client = TestClient(Starlette(routes=[Mount("/api", app=build_admin_app(engine, cache))]))
    data_token = create_virtual_key(engine, team="default").token
    for method, path in (("POST", KEYS), ("GET", USAGE)):
        response = client.request(method, "/api" + path, headers={"Authorization": bearer(data_token)}, json={})
        assert response.status_code == 401, (method, path)
