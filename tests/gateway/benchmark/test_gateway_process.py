"""How the load test calls the Gateway's processes."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, cast

import httpx
from benchmarks.gateway import load
from benchmarks.gateway.drive import Load
from benchmarks.gateway.gateway_process import Gateway, Process, Setup, gateway

from tests.gateway.postgres import scratch_database


async def test_calls_take_the_processes_in_turn_and_one_that_stopped_is_an_outcome(postgres_url: str) -> None:
    with scratch_database(postgres_url, "load") as database, gateway(database, Setup(processes=2)) as up:
        async with load._clients(Load(1, 1, 1)) as free:
            assert await up.caller(free)(1) == "200"
            up.processes[1].stop()
            assert await up.caller(free)(1) == "ConnectError"
            assert await up.caller(free)(2) == "200"


async def test_each_open_call_has_a_client_of_its_own_and_gives_it_back() -> None:
    using: list[object] = []

    class Client:
        async def post(self, *_: object, **__: object) -> httpx.Response:
            assert self not in using
            using.append(self)
            await asyncio.sleep(0.01)
            using.remove(self)
            raise httpx.ReadError("dropped")

    free: list[Any] = [Client() for _ in range(3)]
    call = Gateway(["token"], [Process("http://gateway", cast(Any, None), Path())]).caller(free)

    assert await asyncio.gather(*map(call, range(3))) == ["ReadError"] * 3
    assert len(set(free)) == 3
