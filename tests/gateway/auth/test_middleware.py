"""The middleware refuses before the wrapped app (and any provider) runs, and never logs a secret."""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from typing import Any

import pytest
from sqlalchemy import Engine

from tests.gateway.auth.conftest import bearer, break_sql, forge
from web_router_gateway.auth import Authenticator, KeyAuthMiddleware, Plane, create_virtual_key, generate, set_off
from web_router_gateway.auth.middleware import Scope


class App:
    """Stands in for the provider-facing application: records every scope it is handed."""

    def __init__(self) -> None:
        self.calls: list[Scope] = []

    async def __call__(self, scope: Scope, receive: Any, send: Any) -> None:
        self.calls.append(scope)
        if scope["type"] == "websocket":
            await send({"type": "websocket.accept"})
            return
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})


async def _call(
    middleware: Any,
    *,
    path: str = "/v1/search",
    headers: Sequence[str] = (),
    kind: str = "http",
    client: tuple[str, int] | None = None,
    forwarded_for: Sequence[str] = (),
) -> list[dict[str, Any]]:
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b""}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    raw = [(b"authorization", h.encode()) for h in headers] + [(b"x-forwarded-for", v.encode()) for v in forwarded_for]
    scope: dict[str, Any] = {"type": kind, "path": path, "headers": raw}
    if client is not None:
        scope["client"] = client
    await middleware(scope, receive, send)
    return sent


def _body(sent: list[dict[str, Any]]) -> dict[str, Any]:
    return json.loads(sent[1]["body"])


@pytest.fixture
def app() -> App:
    return App()


@pytest.fixture
def middleware(app: App, data_auth: Authenticator) -> KeyAuthMiddleware:
    return KeyAuthMiddleware(app, data_auth)


async def test_a_good_key_reaches_the_app_with_its_principal(
    engine: Engine, app: App, middleware: KeyAuthMiddleware
) -> None:
    new = create_virtual_key(engine, team="research")
    sent = await _call(middleware, headers=[bearer(new.token)])
    assert sent[0]["status"] == 200
    (scope,) = app.calls
    assert scope["state"]["principal"].team == "research"


@pytest.mark.parametrize("case", ["missing", "corrupt", "unknown", "disabled", "admin-key", "two-headers"])
async def test_refused_requests_never_reach_the_app(
    engine: Engine, app: App, middleware: KeyAuthMiddleware, case: str
) -> None:
    good = create_virtual_key(engine, team="t")
    disabled = create_virtual_key(engine, team="t")
    set_off(engine, Plane.DATA, disabled.kid, off=True)
    headers = {
        "missing": [],
        "corrupt": [bearer(good.token[:-1] + ("a" if good.token[-1] != "a" else "b"))],
        "unknown": [bearer(generate(Plane.DATA).token)],
        "disabled": [bearer(disabled.token)],
        "admin-key": [bearer(generate(Plane.ADMIN).token)],
        "two-headers": [bearer(good.token), bearer(good.token)],
    }[case]
    sent = await _call(middleware, headers=headers)
    assert app.calls == []
    assert sent[0]["status"] == 401
    response_headers = dict(sent[0]["headers"])
    assert response_headers[b"www-authenticate"].startswith(b"Bearer")
    assert response_headers[b"cache-control"] == b"no-store"
    error = _body(sent)["error"]
    assert error["code"] == ("key_disabled" if case == "disabled" else "invalid_key")
    assert error["request_id"] == response_headers[b"x-webrouter-request-id"].decode()
    assert set(error) == {"code", "message", "request_id", "details"} and error["details"] == {}


async def test_health_paths_and_lifespan_pass_without_a_key(app: App, middleware: KeyAuthMiddleware) -> None:
    for path in ("/healthz", "/readyz"):
        assert (await _call(middleware, path=path))[0]["status"] == 200
    await _call(middleware, kind="lifespan")
    assert len(app.calls) == 3


@pytest.mark.parametrize("path", ["/healthz/anything", "/healthzx", "/readyz/", "/v1/healthz"])
async def test_only_the_exact_health_paths_skip_the_key(app: App, middleware: KeyAuthMiddleware, path: str) -> None:
    assert (await _call(middleware, path=path))[0]["status"] == 401 and app.calls == []


async def test_a_websocket_without_a_key_is_closed(app: App, middleware: KeyAuthMiddleware) -> None:
    sent = await _call(middleware, kind="websocket")
    assert sent == [{"type": "websocket.close", "code": 1008}] and app.calls == []


async def test_sql_down_is_a_503_with_retry_after(
    app: App, middleware: KeyAuthMiddleware, monkeypatch: pytest.MonkeyPatch
) -> None:
    break_sql(monkeypatch)
    sent = await _call(middleware, headers=[bearer(generate(Plane.DATA).token)])
    assert sent[0]["status"] == 503 and dict(sent[0]["headers"])[b"retry-after"] == b"1"
    assert dict(sent[0]["headers"])[b"cache-control"] == b"no-store"
    error = _body(sent)["error"]
    assert error["code"] == "not_ready" and error["details"] == {"retryable": True} and app.calls == []


async def test_no_secret_reaches_the_logs_or_the_response(
    engine: Engine, middleware: KeyAuthMiddleware, caplog: pytest.LogCaptureFixture
) -> None:
    good = create_virtual_key(engine, team="t")
    disabled = create_virtual_key(engine, team="t")
    set_off(engine, Plane.DATA, disabled.kid, off=True)
    wrong = forge(Plane.DATA, good.kid, generate(Plane.DATA).token.split("_")[2])
    tokens = [good.token, disabled.token, wrong, good.token[:-1] + "a", generate(Plane.ADMIN).token]
    caplog.set_level(logging.DEBUG)
    bodies = [json.dumps(await _call(middleware, headers=[bearer(token)]), default=repr) for token in tokens]
    assert any("refused" in record.getMessage() for record in caplog.records)
    for token in tokens:
        secret = token.split("_")[2]
        assert secret not in caplog.text and all(secret not in body for body in bodies)
