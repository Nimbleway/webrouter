"""``GET /v1/requests/{id}`` over ASGI: the owner's status, a 404 for everyone else, other paths passed on."""

from __future__ import annotations

import json
from collections.abc import MutableMapping
from typing import Any

import pytest

from tests.gateway.requests.conftest import BODY, new_id, principal
from web_router_gateway.auth import Principal
from web_router_gateway.requests import ClaimCode, ClaimError, ClaimStore, RequestStatusApp, send_error

Message = MutableMapping[str, Any]


async def _inner(scope: Message, _receive: Any, send: Any) -> None:
    await send({"type": "http.response.start", "status": 299, "headers": []})
    await send({"type": "http.response.body", "body": b"inner"})


async def _get(store: ClaimStore, path: str, who: Principal | None, method: str = "GET") -> tuple[int, dict[str, Any]]:
    sent: list[Message] = []

    async def send(message: Message) -> None:
        sent.append(message)

    async def receive() -> Message:
        return {"type": "http.request", "body": b""}

    scope = {"type": "http", "method": method, "path": path, "state": {"principal": who} if who else {}}
    await RequestStatusApp(store, _inner)(scope, receive, send)
    body = sent[1]["body"]
    return sent[0]["status"], json.loads(body) if body != b"inner" else {}


@pytest.fixture
def finished(store: ClaimStore) -> str:
    claim = store.claim(principal(), "search", "k", BODY, new_id())
    store.dispatch(claim)
    store.complete(claim, 200)
    return claim.request_id


async def test_the_owner_reads_metadata_only(store: ClaimStore, finished: str) -> None:
    status, body = await _get(store, f"/v1/requests/{finished}", principal())
    assert status == 200
    assert set(body) == {
        "request_id",
        "operation",
        "state",
        "created_at",
        "completed_at",
        "status_code",
        "error_code",
    }
    assert (body["request_id"], body["state"], body["status_code"]) == (finished, "completed", 200)


@pytest.mark.parametrize("who", [principal(kid="kidbbbbbbbbb"), None])
async def test_anyone_else_gets_the_unknown_id_answer(store: ClaimStore, finished: str, who: Principal | None) -> None:
    taken = await _get(store, f"/v1/requests/{finished}", who)
    unknown = await _get(store, f"/v1/requests/{new_id()}", principal())
    assert taken[0] == unknown[0] == 404
    assert taken[1]["error"]["code"] == unknown[1]["error"]["code"] == "request_not_found"


@pytest.mark.parametrize(("path", "method"), [("/v1/search", "GET"), ("/v1/requests/abc", "GET"), (None, "POST")])
async def test_other_requests_reach_the_app(store: ClaimStore, finished: str, path: str | None, method: str) -> None:
    status, _ = await _get(store, path or f"/v1/requests/{finished}", principal(), method)
    assert status == 299


async def test_a_refused_claim_is_sent_in_the_gateway_error_shape() -> None:
    sent: list[Message] = []

    async def send(message: Message) -> None:
        sent.append(message)

    await send_error(send, ClaimError(ClaimCode.IN_PROGRESS, "a" * 32), "b" * 32)
    headers = dict(sent[0]["headers"])
    assert sent[0]["status"] == 409 and headers[b"retry-after"] == b"1"
    assert headers[b"x-webrouter-request-id"] == b"b" * 32
    error = json.loads(sent[1]["body"])["error"]
    assert (error["code"], error["request_id"]) == ("request_in_progress", "b" * 32)
    assert error["details"] == {"original_request_id": "a" * 32, "status_url": f"/v1/requests/{'a' * 32}"}
