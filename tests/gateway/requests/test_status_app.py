"""``GET /v1/requests/{id}`` over ASGI: the owner's status, a 404 for everyone else, other paths passed on."""

from __future__ import annotations

import json
from collections.abc import MutableMapping
from typing import Any

import pytest
from sqlalchemy.exc import OperationalError

from tests.gateway.requests.conftest import BODY, new_id, principal
from web_router_gateway.auth import Principal
from web_router_gateway.requests import ClaimStore, RequestStatusApp
from web_router_gateway.requests import status as status_module
from web_router_gateway.requests.errors import READ_UNAVAILABLE

Message = MutableMapping[str, Any]


async def _inner(scope: Message, _receive: Any, send: Any) -> None:
    await send({"type": "http.response.start", "status": 299, "headers": []})
    await send({"type": "http.response.body", "body": b"inner"})


async def _get(store: ClaimStore, path: str, who: Principal | None, method: str = "GET") -> tuple[int, Any, Any]:
    sent: list[Message] = []

    async def send(message: Message) -> None:
        sent.append(message)

    async def receive() -> Message:
        return {"type": "http.request", "body": b""}

    scope = {"type": "http", "method": method, "path": path, "state": {"principal": who} if who else {}}
    await RequestStatusApp(store, _inner)(scope, receive, send)
    body = sent[1]["body"]
    return sent[0]["status"], json.loads(body) if body != b"inner" else {}, dict(sent[0]["headers"])


@pytest.fixture
def finished(store: ClaimStore) -> str:
    claim = store.claim(principal(), "search", "k", BODY, new_id())
    store.dispatch(claim)
    store.complete(claim, 200)
    return claim.request_id


async def test_the_owner_reads_metadata_only(store: ClaimStore, finished: str) -> None:
    status, body, headers = await _get(store, f"/v1/requests/{finished}", principal())
    assert status == 200 and headers[b"cache-control"] == b"no-store"
    assert set(body) == {
        "request_id",
        "operation",
        "state",
        "created_at",
        "completed_at",
        "status_code",
    }
    assert (body["request_id"], body["state"], body["status_code"]) == (finished, "completed", 200)


async def test_a_key_moved_to_another_team_still_reads_its_requests(store: ClaimStore, finished: str) -> None:
    status, body, _ = await _get(store, f"/v1/requests/{finished}", principal(team="growth"))
    assert status == 200 and body["request_id"] == finished


@pytest.mark.parametrize("who", [principal(kid="kidbbbbbbbbb"), None])
async def test_anyone_else_gets_the_unknown_id_answer(store: ClaimStore, finished: str, who: Principal | None) -> None:
    taken = await _get(store, f"/v1/requests/{finished}", who)
    unknown = await _get(store, f"/v1/requests/{new_id()}", principal())
    assert taken[0] == unknown[0] == 404
    assert taken[1]["error"]["code"] == unknown[1]["error"]["code"] == "request_not_found"


@pytest.mark.parametrize(("path", "method"), [("/v1/requests/abc", "GET"), (None, "POST")])
async def test_other_requests_reach_the_app(store: ClaimStore, finished: str, path: str | None, method: str) -> None:
    status, *_ = await _get(store, path or f"/v1/requests/{finished}", principal(), method)
    assert status == 299


async def test_a_store_outage_is_refused_in_the_gateway_error_shape(
    store: ClaimStore, finished: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def down(*_args: object) -> None:
        raise OperationalError("SELECT", {}, Exception("connection refused"))

    monkeypatch.setattr(status_module, "read_status", down)
    status, body, headers = await _get(store, f"/v1/requests/{finished}", principal())
    assert (status, body["error"]["code"]) == (503, "idempotency_store_unavailable")
    assert body["error"]["message"] == READ_UNAVAILABLE  # never "nothing was sent"
    assert (headers[b"retry-after"], headers[b"cache-control"]) == (b"1", b"no-store")
    assert headers[b"x-webrouter-request-id"].decode() == body["error"]["request_id"]
