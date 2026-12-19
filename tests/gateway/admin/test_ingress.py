"""Admin routes cannot be reached through data ingress, with any key, under any spelling of the path."""

from __future__ import annotations

import pytest
from sqlalchemy import Engine
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import Mount, Route
from starlette.testclient import TestClient
from tests.gateway.auth.conftest import bearer

from web_router_gateway.admin.app import KEYS, build_admin_app
from web_router_gateway.auth import KeyCache, create_admin_key, create_virtual_key
from web_router_gateway.listeners import data_listener

ADMIN_PATHS = [
    ("POST", KEYS),
    ("GET", f"{KEYS}/ci-bot/usage"),
    ("POST", f"{KEYS}/ci-bot/disable"),
    ("PUT", f"{KEYS}/ci-bot/budgets/day"),
    ("GET", "/ADMIN/v1/keys/ci-bot/usage"),
    ("GET", "//admin/v1/keys/ci-bot/usage"),
    ("GET", "/v1/../admin/v1/keys/ci-bot/usage"),
]


async def _search(_request: Request) -> PlainTextResponse:
    return PlainTextResponse("search")


@pytest.fixture
def data(engine: Engine, cache: KeyCache) -> TestClient:
    return TestClient(data_listener(cache, [Route("/v1/search", _search)]))


@pytest.mark.parametrize(("method", "path"), ADMIN_PATHS)
def test_an_admin_key_on_the_data_listener_is_refused_before_routing(
    data: TestClient, engine: Engine, method: str, path: str
) -> None:
    token = create_admin_key(engine, actor="operator").token
    refused = data.request(method, path, json={"name": "x"}, headers={"Authorization": bearer(token)})
    assert refused.status_code == 401 and refused.json()["error"]["code"] == "invalid_key"


@pytest.mark.parametrize(("method", "path"), ADMIN_PATHS)
def test_a_data_key_finds_no_admin_route_on_the_data_listener(
    data: TestClient, engine: Engine, method: str, path: str
) -> None:
    token = create_virtual_key(engine, team="default").token
    missing = data.request(method, path, json={"name": "x"}, headers={"Authorization": bearer(token)})
    assert missing.status_code == 404
    assert data.get("/v1/search", headers={"Authorization": bearer(token)}).text == "search"


@pytest.mark.parametrize("path", ["/admin", "/admin/v1/keys", "/Admin/", "/admin/x", "//admin//v1"])
def test_the_data_listener_refuses_a_route_under_the_admin_prefix(cache: KeyCache, path: str) -> None:
    with pytest.raises(ValueError, match="never serves the admin prefix"):
        data_listener(cache, [Route(path, _search)])
    with pytest.raises(ValueError, match="never serves the admin prefix"):
        data_listener(cache, [Mount(path, routes=[])])


@pytest.mark.parametrize("path", ["", "/v1", "/internal"])
def test_the_data_listener_refuses_the_admin_app_under_any_path(engine: Engine, cache: KeyCache, path: str) -> None:
    with pytest.raises(ValueError, match="serves admin routes"):
        data_listener(cache, [Mount(path, app=build_admin_app(engine))])


@pytest.mark.parametrize("path", ["/", "/administrator", "/v1/admin", "/admins"])
def test_ordinary_data_routes_are_allowed(cache: KeyCache, path: str) -> None:
    data_listener(cache, [Route(path, _search), Mount("/sub", app=Starlette())])
