"""One Gateway process of the two-process tests: authentication, the executor and recovery over a shared database.

``python -m tests.gateway.integration.gateway_process <url> <grants> <books>``: ``url`` is the PostgreSQL database
the processes share, ``grants`` a JSON map of key id to ``[credential set, backends or null]``, and ``books`` the
file the process writes its fake vendor's books to when it dies at an armed point. It reads one JSON command per
line, ``{"id": n, "op": ..., ...}``, runs each as it arrives, and writes
``{"id": n, "result": ...}``, or ``"error"``, when one ends.
A closed gate holds every vendor call on arrival until it opens, so a test sees the racing copies refused first.
"""

from __future__ import annotations

import asyncio
import json
import sys
import threading
from dataclasses import asdict
from pathlib import Path
from typing import Any

from tests.fixtures.fake_provider import FakeVendor, Step
from tests.fixtures.fake_provider.ledger import Call as Booked
from tests.fixtures.fake_provider.vendor import Accept
from tests.gateway.integration.conftest import Rig
from tests.gateway.integration.kill_child import _arm
from tests.gateway.integration.test_poisoning import POISONED
from tests.gateway.isolation.accounts import ALIASES, CHAIN, FIRST, async_router
from tests.gateway.isolation.gateway_adapter import GatewayPool
from tests.gateway.storage.conftest import postgres_target
from web_router_gateway.auth import Authenticator, AuthError, KeyCache, Plane
from web_router_gateway.auth.records import set_off
from web_router_gateway.execution import Call, ExecutionError, Grant
from web_router_gateway.requests import ClaimError
from web_router_gateway.server import recovery
from web_router_gateway.storage.store import open_store

SENT = "sent"


class _GatedVendor(FakeVendor):
    def __init__(self) -> None:
        super().__init__(ALIASES)
        self.gate = asyncio.Event()
        self.gate.set()
        self.parked = 0

    async def aserve(
        self, provider: str, method: str, api_key: str | None, subject: str, accept: Accept = None
    ) -> Booked:
        self.parked += 1
        await self.gate.wait()
        return await super().aserve(provider, method, api_key, subject, accept)


class _Process:
    def __init__(self, url: str, grants: dict[str, Grant], books: Path, vendor: _GatedVendor) -> None:
        target = postgres_target(url)
        self.rig = Rig(target, open_store(target.config, environ=target.environ), GatewayPool(FIRST, async_router))
        self.executor = self.rig.executor(grants=grants)
        self.keys = Authenticator(Plane.DATA, KeyCache(self.rig.engine))
        self.books, self.vendor = books, vendor

    async def run(self, token: str, subject: str, request_id: str, retry_key: str | None = None) -> str:
        """``sent``, or the code the call was refused with: by authentication, its claim or the executor."""
        try:
            key = await asyncio.to_thread(self.keys.authenticate, f"Bearer {token}")
            await self.executor.run(
                key, Call("search", {"query": subject}, "auto"), request_id=request_id, retry_key=retry_key
            )
        except (AuthError, ClaimError, ExecutionError) as refused:
            return str(refused.code)
        return SENT

    async def authenticate(self, token: str) -> str:
        """``sent`` when the key would be let through, or the code it is refused with."""
        try:
            await asyncio.to_thread(self.keys.authenticate, f"Bearer {token}")
        except AuthError as refused:
            return str(refused.code)
        return SENT

    async def script(self, provider: str, steps: list[dict[str, Any]]) -> None:
        self.vendor.script(provider, "search", *(Step(**step) for step in steps))

    async def parked(self) -> int:
        """How many vendor calls have reached the gate."""
        return self.vendor.parked

    async def gate(self, open_: bool) -> None:
        (self.vendor.gate.set if open_ else self.vendor.gate.clear)()

    async def arm(self, point: str) -> None:
        _arm(point, self.vendor, self.books)

    async def disable(self, kid: str) -> bool:
        return await asyncio.to_thread(set_off, self.rig.engine, Plane.DATA, kid, True)

    async def recover(self) -> int:
        """One recovery pass, as ``up`` runs it as it starts and every minute after."""
        return await asyncio.to_thread(recovery._recover, self.rig.engine)

    async def poison(self, credential_set: str) -> None:
        self.rig.gateway.rotate(credential_set, POISONED)

    async def booked(self) -> list[dict[str, Any]]:
        return [asdict(call) for call in self.vendor.ledger.calls]


async def _answer(process: _Process, command: dict[str, Any]) -> None:
    ident, op = command.pop("id"), command.pop("op")
    try:
        answer = {"id": ident, "result": await getattr(process, op)(**command)}
    except Exception as error:  # reported to the test, which would otherwise wait for an answer that never comes
        answer = {"id": ident, "error": f"{type(error).__name__}: {error}"}
    sys.stdout.write(json.dumps(answer) + "\n")
    sys.stdout.flush()


async def main(url: str, grants: str, books: str) -> None:
    by_kid = {
        kid: Grant(cset, providers=None if only is None else frozenset(only))
        for kid, (cset, only) in json.loads(grants).items()
    }
    vendor = _GatedVendor()
    with vendor.installed(*CHAIN, methods=["search"]):
        process = _Process(url, by_kid, Path(books), vendor)
        loop, running = asyncio.get_running_loop(), set[asyncio.Task[None]]()
        done = asyncio.Event()

        def spawn(line: str) -> None:
            task = loop.create_task(_answer(process, json.loads(line)))
            running.add(task)
            task.add_done_callback(running.discard)

        def read() -> None:
            for line in sys.stdin:
                loop.call_soon_threadsafe(spawn, line)
            loop.call_soon_threadsafe(done.set)

        threading.Thread(target=read, daemon=True).start()
        await _answer(process, {"id": 0, "op": "booked"})  # ready: the first answer
        await done.wait()


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:4]))
