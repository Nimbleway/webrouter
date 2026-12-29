"""Shared helpers: an ASGI call recorder, a hand-moved clock and a dependency the test switches on and off."""

from __future__ import annotations

import json
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from web_router_gateway.auth.middleware import App, Scope
from web_router_gateway.observability import Dependency, ScrapeAuth


@dataclass
class Reply:
    status: int
    headers: dict[str, str]
    body: bytes

    def json(self) -> Any:
        return json.loads(self.body)


async def call(app: App, path: str, *, method: str = "GET", headers: Sequence[tuple[str, str]] = ()) -> Reply:
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b""}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    scope: Scope = {
        "type": "http",
        "method": method,
        "path": path,
        "headers": [(name.lower().encode(), value.encode("latin-1")) for name, value in headers],
    }
    await app(scope, receive, send)
    start, body = sent[0], sent[1]
    names = {name.decode(): value.decode() for name, value in start["headers"]}
    return Reply(start["status"], names, body["body"])


class Inner:
    """Stands in for a listener's own app: records the paths it was handed."""

    def __init__(self) -> None:
        self.paths: list[str] = []

    async def __call__(self, scope: Scope, receive: Any, send: Any) -> None:
        self.paths.append(scope["path"])
        await send({"type": "http.response.start", "status": 299, "headers": []})
        await send({"type": "http.response.body", "body": b"inner"})


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@dataclass
class Switch:
    """A dependency check the test breaks, hangs and repairs; it counts how often it ran."""

    up: bool = True
    runs: int = 0
    gate: threading.Event | None = None

    def check(self) -> None:
        self.runs += 1
        if self.gate is not None:
            self.gate.wait(5)
        if not self.up:
            raise ConnectionError("connection refused to postgresql://user:hunter2@db/gateway")

    def dependency(self, name: str = "database", *, shared: bool = True) -> Dependency:
        return Dependency(name, self.check, shared=shared)


def stall(auth: ScrapeAuth) -> tuple[threading.Event, threading.Event, list[bool]]:
    """Hold ``auth``'s token read until the returned release is set; ``daemon`` records its thread."""
    started, release, daemon = threading.Event(), threading.Event(), []
    expected = auth.expected

    def stalled() -> tuple[str, ...]:
        daemon.append(threading.current_thread().daemon)
        started.set()
        release.wait(5)
        return expected()

    auth.expected = stalled  # type: ignore[method-assign]
    return started, release, daemon
