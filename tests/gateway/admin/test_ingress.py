"""Admin routes cannot be reached through data ingress, with any key, under any spelling of the path."""

from __future__ import annotations

import pytest
from sqlalchemy import Engine
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import BaseRoute, Host, Mount, Route
from starlette.testclient import TestClient
from tests.gateway.auth.conftest import bearer

from web_router_gateway.admin.app import KEYS, build_admin_app
from web_router_gateway.auth import (
    Authenticator,
    KeyAuthMiddleware,
    KeyCache,
    Plane,
    create_admin_key,
    create_virtual_key,
)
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
        data_listener(cache, [Mount(path, app=build_admin_app(engine, cache))])


@pytest.mark.parametrize("path", ["/", "/administrator", "/v1/admin", "/admins"])
def test_ordinary_data_routes_are_allowed(cache: KeyCache, path: str) -> None:
    data_listener(cache, [Route(path, _search), Mount("/sub", app=Starlette())])


def _nested(engine: Engine, cache: KeyCache) -> list[list[BaseRoute]]:
    admin = build_admin_app(engine, cache)
    return [
        [Mount("", routes=[Route("/admin/v1/keys", _search)])],
        [Mount("/api", routes=[Mount("/x", app=admin)])],
        [Mount("", routes=[Mount("/ADMIN/", routes=[])])],
        [Host("internal", app=admin)],
        [Mount("/x", app=KeyAuthMiddleware(admin, Authenticator(Plane.DATA, KeyCache(engine))))],
    ]


@pytest.mark.parametrize("index", range(5))
def test_the_admin_app_or_prefix_is_refused_at_any_depth(engine: Engine, cache: KeyCache, index: int) -> None:
    with pytest.raises(ValueError, match="never serves the admin prefix"):
        data_listener(cache, _nested(engine, cache)[index])


def test_an_admin_path_added_after_build_is_still_404(engine: Engine, cache: KeyCache) -> None:
    routes: list[BaseRoute] = [Route("/v1/search", _search)]
    client = TestClient(data_listener(cache, routes))
    client.app.app.app.router.routes.append(Route("/admin/v1/keys", _search))  # type: ignore[attr-defined]
    token = create_virtual_key(engine, team="default").token
    assert client.get("/admin/v1/keys", headers={"Authorization": bearer(token)}).status_code == 404


def test_a_route_tree_too_deep_to_inspect_is_refused(engine: Engine, cache: KeyCache) -> None:
    mounts: list[BaseRoute] = [Mount("/api", app=build_admin_app(engine, cache))]
    for level in range(20):
        mounts = [Mount(f"/l{level}", routes=mounts)]
    with pytest.raises(ValueError, match="too deep to inspect"):
        data_listener(cache, mounts)
    data_listener(cache, [Mount("/a", routes=[Mount("/b", routes=[Route("/c", _search)])])])


def test_a_middleware_stack_too_deep_to_inspect_is_refused(engine: Engine, cache: KeyCache) -> None:
    app = build_admin_app(engine, cache)
    for _ in range(20):
        app = KeyAuthMiddleware(app, Authenticator(Plane.ADMIN, cache))
    with pytest.raises(ValueError, match="too deep to inspect"):
        data_listener(cache, [Mount("/api", app=app)])
