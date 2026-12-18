"""REST and MCP share one guard: a key's address ranges are enforced with 403 before the app runs."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

import pytest
import uvicorn
from sqlalchemy import Engine
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from tests.gateway.auth.conftest import bearer
from web_router_gateway.auth import Authenticator, KeyAuthMiddleware, create_virtual_key
from web_router_gateway.auth.middleware import Scope
from web_router_gateway.config.schema_server import ClientIp
from web_router_gateway.middleware.asgi import UVICORN_OPTIONS, guard

PROXY = "10.0.0.5"
INSIDE = "203.0.113.7"  # inside the key's range
OUTSIDE = "198.51.100.1"
RANGE = "203.0.113.0/24"
FORWARDED = ClientIp(mode="forwarded", trusted_proxies=(PROXY,))
# Each Gateway transport is an ASGI app behind the same guard; MCP may also arrive as a WebSocket.
TRANSPORTS = [("rest", "http", "/v1/search"), ("mcp", "http", "/mcp"), ("mcp", "websocket", "/mcp")]


class Spend:
    """Stands in for a transport app: every call it sees would plan and pay for provider work."""

    def __init__(self) -> None:
        self.calls: list[Scope] = []

    async def __call__(self, scope: Scope, receive: Any, send: Any) -> None:
        self.calls.append(scope)
        if scope["type"] == "websocket":
            await send({"type": "websocket.accept"})
            return
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})


async def _call(app: Any, token: str, peer: str, xff: Sequence[str] = (), transport: tuple[str, ...] = TRANSPORTS[0]):
    _, kind, path = transport
    headers = [(b"authorization", bearer(token).encode())] + [(b"x-forwarded-for", v.encode()) for v in xff]
    scope = {"type": kind, "path": path, "headers": headers, "client": (peer, 40000)}
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "websocket.connect" if kind == "websocket" else "http.request", "body": b""}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    await app(scope, receive, send)
    if kind == "websocket":
        return 403 if sent[0]["type"] == "websocket.close" else 200
    return sent[0]["status"]


@pytest.fixture
def spend() -> Spend:
    return Spend()


@pytest.fixture
def restricted(engine: Engine) -> str:
    return create_virtual_key(engine, team="t", allowed_cidrs=(RANGE,)).token


@pytest.mark.parametrize("transport", TRANSPORTS)
async def test_two_clients_behind_one_proxy_only_the_one_inside_passes(
    spend: Spend, data_auth: Authenticator, restricted: str, transport: tuple[str, ...]
) -> None:
    app = guard(spend, data_auth, FORWARDED)
    assert await _call(app, restricted, PROXY, [INSIDE], transport) == 200
    assert await _call(app, restricted, PROXY, [OUTSIDE], transport) == 403
    assert len(spend.calls) == 1, "a refused call reached the app"
    assert str(spend.calls[0]["state"]["client_ip"].address) == INSIDE


@pytest.mark.parametrize(
    ("peer", "xff"),
    [
        (OUTSIDE, [INSIDE]),  # untrusted peer claiming an inside address
        (PROXY, []),  # missing header
        (PROXY, ["garbage"]),  # malformed hop
        (PROXY, [PROXY]),  # only trusted hops
        (PROXY, [f"{INSIDE}, {OUTSIDE}"]),  # spoofed leftmost entry
    ],
)
async def test_an_unusable_or_outside_source_is_refused_before_spend(
    spend: Spend, data_auth: Authenticator, restricted: str, peer: str, xff: list[str]
) -> None:
    assert await _call(guard(spend, data_auth, FORWARDED), restricted, peer, xff) == 403
    assert spend.calls == []


async def test_direct_mode_ignores_a_forged_header(spend: Spend, data_auth: Authenticator, restricted: str) -> None:
    app = guard(spend, data_auth, ClientIp())
    assert await _call(app, restricted, OUTSIDE, [INSIDE]) == 403
    assert await _call(app, restricted, INSIDE, [OUTSIDE]) == 200


async def test_source_nat_hides_the_client_and_the_key_refuses(
    spend: Spend, data_auth: Authenticator, restricted: str
) -> None:
    # A load balancer that rewrites the source: the Gateway sees only its address, never the client's.
    assert await _call(guard(spend, data_auth, ClientIp()), restricted, "192.0.2.10") == 403


@pytest.mark.parametrize(("peer", "xff"), [(OUTSIDE, [INSIDE]), (PROXY, []), (PROXY, ["garbage"])])
async def test_an_unrestricted_key_is_not_held_to_any_address(
    engine: Engine, spend: Spend, data_auth: Authenticator, peer: str, xff: list[str]
) -> None:
    token = create_virtual_key(engine, team="t").token
    assert await _call(guard(spend, data_auth, FORWARDED), token, peer, xff) == 200


async def test_without_the_client_ip_layer_a_restricted_key_is_refused(
    spend: Spend, data_auth: Authenticator, restricted: str
) -> None:
    assert await _call(KeyAuthMiddleware(spend, data_auth), restricted, INSIDE) == 403


async def test_the_refusal_is_a_typed_403_that_names_no_address(
    spend: Spend, data_auth: Authenticator, restricted: str
) -> None:
    sent: list[dict[str, Any]] = []

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    headers = [(b"authorization", bearer(restricted).encode())]
    scope = {"type": "http", "path": "/v1/search", "client": (OUTSIDE, 1), "headers": headers}
    await guard(spend, data_auth, ClientIp())(scope, None, send)  # type: ignore[arg-type]
    body = json.loads(sent[1]["body"])
    assert (sent[0]["status"], body["error"]["code"]) == (403, "ip_not_allowed")
    assert OUTSIDE not in sent[1]["body"].decode()


@pytest.mark.parametrize("path", ["/healthz", "/readyz"])
async def test_health_paths_stay_open_to_any_address(spend: Spend, data_auth: Authenticator, path: str) -> None:
    assert await _call(guard(spend, data_auth, FORWARDED), "", OUTSIDE, transport=("rest", "http", path)) == 200


def test_the_server_options_keep_uvicorn_from_rewriting_the_peer(spend: Spend) -> None:
    config = uvicorn.Config(spend, **UVICORN_OPTIONS)
    config.load()
    assert not isinstance(config.loaded_app, ProxyHeadersMiddleware)
    default = uvicorn.Config(spend)
    default.load()
    assert isinstance(default.loaded_app, ProxyHeadersMiddleware), "uvicorn's default changed; recheck this guard"
