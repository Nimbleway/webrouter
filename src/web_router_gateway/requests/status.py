"""``GET /v1/requests/{id}``: a claimed request's status, shown only to the key that made it.

Another key, even one of the same team, gets the same 404 as an ID that never existed, so a request
ID is never proof of anything. The answer is metadata only: no inputs, no retry key, no response.
"""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from web_router_gateway.auth import Plane, Principal
from web_router_gateway.auth.middleware import REQUEST_ID_HEADER, App, Receive, Scope, Send
from web_router_gateway.auth.records import utc
from web_router_gateway.requests.errors import STATUS_PATH, ClaimCode, ClaimError
from web_router_gateway.requests.states import ClaimState
from web_router_gateway.requests.store import ClaimStore
from web_router_gateway.storage.models import request_claim as rc

PATH = re.compile(re.escape(STATUS_PATH).replace(r"\{request_id\}", "(?P<request_id>[0-9a-f]{32})"))


@dataclass(frozen=True)
class RequestStatus:
    request_id: str
    operation: str
    state: ClaimState
    created_at: datetime
    completed_at: datetime | None
    status_code: int | None
    error_code: str | None

    def body(self) -> dict[str, object]:
        completed = self.completed_at.isoformat() if self.completed_at else None
        return {
            "request_id": self.request_id,
            "operation": self.operation,
            "state": self.state.value,
            "created_at": self.created_at.isoformat(),
            "completed_at": completed,
            "status_code": self.status_code,
            "error_code": self.error_code,
        }


def read_status(store: ClaimStore, principal: Principal, request_id: str) -> RequestStatus | None:
    """The request's status if ``principal``'s key made it; ``None`` otherwise."""
    if principal.plane is not Plane.DATA:
        return None
    owner = (rc.c.request_id == request_id, rc.c.kid == principal.kid, rc.c.team == principal.team)
    with store.engine.connect() as connection:
        row = connection.execute(select(rc).where(*owner)).mappings().one_or_none()
    if row is None:
        return None
    state = ClaimState(row["state"])
    lease_until = utc(row["lease_until"])
    if state is ClaimState.DISPATCHED and lease_until is not None and store.now() >= lease_until:
        state = ClaimState.UNCERTAIN  # the holder is gone; the next retry records it
    created = utc(row["created_at"]) or row["created_at"]
    return RequestStatus(
        request_id, row["operation"], state, created, utc(row["completed_at"]), row["status_code"], row["error_code"]
    )


class RequestStatusApp:
    """Serves ``GET /v1/requests/{id}`` behind the key middleware and hands every other request to ``app``."""

    def __init__(self, store: ClaimStore, app: App) -> None:
        self.store = store
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        match = PATH.fullmatch(scope.get("path", "")) if scope["type"] == "http" else None
        if match is None or scope.get("method") != "GET":
            await self.app(scope, receive, send)
            return
        principal = (scope.get("state") or {}).get("principal")
        status: RequestStatus | None = None
        try:
            if isinstance(principal, Principal):
                status = await asyncio.to_thread(read_status, self.store, principal, match["request_id"])
        except SQLAlchemyError:
            await send_error(send, ClaimError(ClaimCode.STORE_UNAVAILABLE))
            return
        if status is None:
            await send_error(send, ClaimError(ClaimCode.NOT_FOUND))
            return
        await send_json(send, 200, status.body(), uuid.uuid4().hex)


async def send_error(send: Send, error: ClaimError, request_id: str | None = None) -> None:
    """Send a refusal in the Gateway's error shape; the proxy uses this for a refused claim too."""
    request_id = request_id or uuid.uuid4().hex
    await send_json(send, error.status, error.body(request_id), request_id, error.headers())


async def send_json(
    send: Send, status: int, body: dict[str, object], request_id: str, extra: list[tuple[bytes, bytes]] | None = None
) -> None:
    payload = json.dumps(body).encode()
    headers = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(payload)).encode()),
        (b"cache-control", b"no-store"),
        (REQUEST_ID_HEADER, request_id.encode()),
        *(extra or []),
    ]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": payload})
