"""Two Gateway processes (:mod:`.gateway_process`) over one PostgreSQL database, and the keys they serve.

The test process opens the same database itself, as :class:`Rig`, to mint keys, read the ledger and check the trace.
Each process books its vendor calls in a fake vendor of its own; :func:`merge` books them all in the test's vendor,
so the trace sees every attempt either process made, a killed process's included.
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import signal
import sys
from collections.abc import AsyncIterator, Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from tests.fixtures.fake_provider import FakeVendor, Step
from tests.gateway.execution.conftest import TEAM
from tests.gateway.integration.conftest import Rig
from tests.gateway.integration.trace import replay
from tests.gateway.storage.conftest import DATABASE_VARIABLE
from web_router_gateway.auth import Plane, Principal, create_virtual_key

ROOT = Path(__file__).resolve().parents[3]
ANSWER_SECONDS = 60


@dataclass
class GatewayProcess:
    process: asyncio.subprocess.Process
    books: Path
    reader: asyncio.Future[None] | None = None
    _ids: itertools.count[int] = field(default_factory=lambda: itertools.count(1))
    _waiting: dict[int, asyncio.Future[Any]] = field(default_factory=dict)

    async def ask(self, op: str, **arguments: Any) -> Any:
        """Send one command and wait for its answer; commands sent together run together."""
        ident = next(self._ids)
        self._waiting[ident] = answer = asyncio.get_running_loop().create_future()
        assert self.process.stdin is not None
        self.process.stdin.write((json.dumps({"id": ident, "op": op, **arguments}) + "\n").encode())
        return await asyncio.wait_for(answer, ANSWER_SECONDS)

    async def _read(self) -> None:
        assert self.process.stdout is not None
        async for line in self.process.stdout:
            answer = json.loads(line)
            waiting = self._waiting.pop(answer["id"])
            if waiting.done():  # a caller that gave up has cancelled it
                continue
            if "error" in answer:
                waiting.set_exception(AssertionError(f"the process failed: {answer['error']}"))
            else:
                waiting.set_result(answer["result"])
        stderr = await self.process.stderr.read() if self.process.stderr else b""
        for waiting in [left for left in self._waiting.values() if not left.done()]:
            waiting.set_exception(ConnectionError(f"the process ended: {stderr.decode()[-2000:]}"))

    async def killed(self) -> list[dict[str, Any]]:
        """Wait for a death at an armed point; returns the books it wrote first."""
        assert await asyncio.wait_for(self.process.wait(), ANSWER_SECONDS) == -signal.SIGKILL
        return list(json.loads(self.books.read_text(encoding="utf-8")))


@dataclass
class Pair:
    """The test's own view of the database, the processes serving it, and the processes that died.

    ``spawned`` holds every child from the moment it starts, ready or not, so cleanup reaches each one.
    """

    rig: Rig
    grants: dict[str, tuple[str, list[str] | None]]
    tmp: Path
    serving: list[GatewayProcess] = field(default_factory=list)
    dead: list[list[dict[str, Any]]] = field(default_factory=list)
    spawned: list[GatewayProcess] = field(default_factory=list)

    async def start(self) -> GatewayProcess:
        url = self.rig.target.environ[DATABASE_VARIABLE]
        books = self.tmp / f"books-{len(self.spawned)}.json"
        child = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "tests.gateway.integration.gateway_process", url, json.dumps(self.grants),
            str(books), cwd=ROOT, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, limit=2**24,
        )  # fmt: skip
        started = GatewayProcess(child, books)
        self.spawned.append(started)
        started._waiting[0] = ready = asyncio.get_running_loop().create_future()  # its first answer: it is up
        started.reader = asyncio.ensure_future(started._read())
        await asyncio.wait_for(ready, ANSWER_SECONDS)
        self.serving.append(started)
        return started

    async def each(self, op: str, **arguments: Any) -> list[Any]:
        """Send one command to every serving process at once."""
        return list(await asyncio.gather(*(process.ask(op, **arguments) for process in self.serving)))

    async def kill(self, process: GatewayProcess) -> None:
        self.serving.remove(process)
        self.dead.append(await process.killed())

    def key(self, credential_set: str, backends: Iterable[str] | None = None) -> tuple[str, Principal]:
        """A new virtual key of the rig's team on ``credential_set``: its token and principal."""
        minted = create_virtual_key(self.rig.engine, team=TEAM)
        self.grants[minted.kid] = (credential_set, None if backends is None else sorted(backends))
        return minted.token, Principal(Plane.DATA, minted.kid, TEAM, None, None, frozenset())

    async def merge(self, vendor: FakeVendor) -> None:
        """Book every call either process made in ``vendor``: the dead processes' first, then the live ones'."""
        for books in [*self.dead, *[await process.ask("booked") for process in self.serving]]:
            replay(vendor, books)


@contextlib.asynccontextmanager
async def pair(rig: Rig, tmp: Path) -> AsyncIterator[Pair]:
    """Two processes come up once the keys exist; :meth:`Pair.key` must run before :meth:`Pair.start`."""
    built = Pair(rig, {}, tmp)
    try:
        yield built
    finally:
        for process in built.spawned:
            if process.process.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    process.process.kill()
            await process.process.wait()


async def all_but(gateways: Pair, calls: list[asyncio.Future[str]], held: int) -> None:
    """Wait until all but ``held`` of ``calls`` have answered and those ``held`` wait at the processes' closed gates.

    Fails if a held call got past a gate: with the gates closed, nothing may be booked yet.
    """
    async with asyncio.timeout(ANSWER_SECONDS):
        while sum(call.done() for call in calls) + (parked := sum(await gateways.each("parked"))) < len(calls):
            pass  # each round trip to the processes yields to the calls
    assert parked == held, f"{parked} calls got through, {held} expected"
    assert await gateways.each("booked") == [[]] * len(gateways.serving), "a call got past a closed gate"


def ok(charge_usd: float, count: int) -> list[dict[str, Any]]:
    """``count`` successful vendor answers, each charging ``charge_usd``, as the ``script`` command takes them."""
    return [asdict(Step.ok(charge_usd))] * count
