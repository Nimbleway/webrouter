"""Run one paid call in a process of its own and die by SIGKILL at a chosen point. No cleanup runs.

``python -m tests.gateway.integration.kill_child <dialect> <where> <point> <books>``:
``where`` is the SQLite data directory or the PostgreSQL URL. ``point`` is one of :data:`POINTS`. Right before it
dies the child writes the fake vendor's books to the JSON file ``books``: the vendor outlives the Gateway, and the
parent reconciles against what it billed.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

from tests.fixtures.fake_provider import FakeVendor, Step
from tests.gateway.integration.conftest import WIDE, Rig
from tests.gateway.isolation.accounts import ALIASES, CHAIN, FIRST, async_router
from tests.gateway.isolation.gateway_adapter import GatewayPool
from tests.gateway.storage.conftest import postgres_target, sqlite_target
from web_router_gateway.execution import Call
from web_router_gateway.execution import dispatch as dispatch_module
from web_router_gateway.execution import pipeline as pipeline_module
from web_router_gateway.storage.store import open_store

SUBJECT = CRASHED = "killed"
RETRY_KEY = "key-killed"
SEARCH = Call("search", {"query": SUBJECT}, "auto")
CHARGE_USD = 0.0015
"""Above the 0.001 list price, so recovery at the estimate differs from what the vendor billed."""
POINTS = ("before_claim", "before_send", "after_send", "after_commit")
"""Held, nothing claimed; claimed and marked sent, nothing sent; sent and billed by the vendor, nothing settled;
settled and committed, the answer and the claim's completion never recorded."""


def _die(vendor: FakeVendor, books: Path) -> None:
    books.write_text(json.dumps([asdict(call) for call in vendor.ledger.calls]), encoding="utf-8")
    os.kill(os.getpid(), signal.SIGKILL)


def _arm(point: str, vendor: FakeVendor, books: Path) -> None:
    """Replace the step after ``point`` with a death."""

    def die(*_: Any, **__: Any) -> Any:
        _die(vendor, books)

    real_settle = dispatch_module.settle_call

    def settle_then_die(*args: Any) -> None:
        real_settle(*args)
        _die(vendor, books)

    patches = {
        "before_claim": (pipeline_module, "paid_call", die),
        "before_send": (pipeline_module, "dispatch", die),
        "after_send": (dispatch_module, "settle_call", die),
        "after_commit": (dispatch_module, "settle_call", settle_then_die),
    }
    module, name, replacement = patches[point]
    setattr(module, name, replacement)


async def main(dialect: str, where: str, point: str, books: str) -> None:
    target = sqlite_target(Path(where)) if dialect == "sqlite" else postgres_target(where)
    vendor = FakeVendor(ALIASES)
    vendor.script("vendor-a", "search", Step.ok(CHARGE_USD))
    with vendor.installed(*CHAIN, methods=["search"]):
        rig = Rig(target, open_store(target.config, environ=target.environ), GatewayPool(FIRST, async_router))
        _arm(point, vendor, Path(books))
        await rig.executor().run(WIDE, SEARCH, request_id=CRASHED, retry_key=RETRY_KEY)
    raise SystemExit("the call finished: the kill point was never reached")


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:5]))
