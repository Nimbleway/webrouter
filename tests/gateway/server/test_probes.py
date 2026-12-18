"""The probes: liveness always, readiness only between a ready store and a stop signal."""

from __future__ import annotations

from collections.abc import Callable

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from web_router_gateway.server import Health, admin_app, data_app

App = Callable[[Health], Starlette]
APPS = pytest.mark.parametrize("make", [data_app, admin_app], ids=["data", "admin"])


@APPS
def test_liveness_answers_before_the_store_is_ready(make: App) -> None:
    response = TestClient(make(Health())).get("/healthz")
    assert (response.status_code, response.json()) == (200, {"status": "ok"})


@APPS
@pytest.mark.parametrize(
    ("health", "code", "status"),
    [
        (Health(), 503, "starting"),
        (Health(ready=True), 200, "ready"),
        (Health(ready=True, draining=True), 503, "draining"),
    ],
)
def test_readiness_follows_the_process(make: App, health: Health, code: int, status: str) -> None:
    response = TestClient(make(health)).get("/readyz")
    assert (response.status_code, response.json()) == (code, {"status": status})


@APPS
def test_nothing_else_is_served(make: App) -> None:
    client = TestClient(make(Health(ready=True)))
    assert client.get("/admin/v1").status_code == 404
    assert client.post("/healthz").status_code == 405
