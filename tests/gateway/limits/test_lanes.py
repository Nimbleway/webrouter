"""A lane's limits: one cap for every team on it, whatever its credential sets and secrets, and none for other lanes."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from tests.fixtures.fake_provider import FakeVendor
from tests.fixtures.fake_provider.providers import FakeSearch
from tests.gateway.api.conftest import HOLDS_A, Rig, dns, rig, vendor
from tests.gateway.api.test_refusals import refusal
from tests.gateway.execution.conftest import SET, config
from tests.gateway.limits.conftest import principal
from tests.gateway.mcp.conftest import call, refused
from web_router.types import SearchRequest, SearchResponse
from web_router_gateway.auth import create_virtual_key
from web_router_gateway.config import GatewayConfig
from web_router_gateway.limits import LimitCode, Limiter, LimitError
from web_router_gateway.providers import gateway_pool

__all__ = ["dns", "rig", "vendor"]

SEARCH = {"query": "books", "provider": "vendor-a"}
EXTRACT = {"urls": ["https://docs.example/a"], "provider": "vendor-a"}


def _config(bulk: dict[str, int], **limits: Any) -> GatewayConfig:
    """Teams ``research`` and ``crawler`` on lane ``bulk``, ``support`` on an open ``live``, ``ops`` on none."""
    lanes = [{"id": "live", "sets": [{"set": SET}]}, {"id": "bulk", "sets": [{"set": SET}], "limits": bulk}]
    on = {"research": "bulk", "crawler": "bulk", "support": "live", "ops": None}
    teams = [{"id": team, "lane": lane} for team, lane in on.items()]
    return config(**HOLDS_A, lanes=lanes, teams=teams, limits=limits)


async def _enter(gate: Limiter, kid: str, team: str | None) -> None:
    async with gate.admit(principal(kid, team)):
        pass


async def test_a_full_lane_refuses_every_team_on_it_and_no_other_caller() -> None:
    gate = Limiter.from_config(_config({"max_concurrency": 1}, key={"max_concurrency": 1}))
    async with gate.admit(principal("kid000000001", "research")):
        for _ in range(2):  # the second try finds the key's own slot given back
            with pytest.raises(LimitError) as full:
                await _enter(gate, "kid000000002", "crawler")
            assert (full.value.code, full.value.kind) == (LimitCode.LANE_SATURATED, "lane")
        for kid, team in (("kid000000003", "support"), ("kid000000004", "ops"), ("kid000000005", None)):
            await _enter(gate, kid, team)
    await _enter(gate, "kid000000002", "crawler")


async def test_a_call_waits_for_a_lane_slot_as_long_as_the_config_says() -> None:
    gate = Limiter.from_config(_config({"max_concurrency": 1}, wait_seconds=5))
    async with gate.admit(principal("kid000000001", "research")):
        waiting = asyncio.create_task(_enter(gate, "kid000000002", "crawler"))
        await asyncio.sleep(0.01)
        assert not waiting.done()
    await asyncio.wait_for(waiting, 1)


async def test_more_sets_and_new_secrets_add_no_room_to_a_lane(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    accounts = [{"id": one, "vendor": "vendor-a", "values": {"api_key": f"env:{one.upper()}"}} for one in ("a", "b")]
    gateway = config(
        credentials=accounts,
        credential_sets=[{"id": one["id"], "members": [one["id"]]} for one in accounts],
        lanes=[{"id": "bulk", "sets": [{"set": "a"}, {"set": "b"}], "limits": {"max_concurrency": 4}}],
        teams=[{"id": "research", "lane": "bulk"}],
    )
    old, new = {"A": "test-old-a", "B": "test-old-b"}, {"A": "test-new-a", "B": "test-new-b"}
    environ = dict(old)
    sent: list[str | None] = []
    running: list[asyncio.Task[httpx.Response]] = []
    answer = asyncio.Event()

    async def held(self: FakeSearch, request: SearchRequest) -> SearchResponse:
        sent.append(self.api_key)
        await answer.wait()
        return SearchResponse(provider="vendor-a", query=request.query, cost_usd=0.001, cost_source="reported")

    async def send_two(client: httpx.AsyncClient) -> None:
        for _ in range(2):  # one at a time, so each call draws the set after the last one sent
            running.append(asyncio.create_task(client.post("/v1/search", json=SEARCH)))
            async with asyncio.timeout(10):
                while len(sent) < len(running):
                    await asyncio.sleep(0.01)

    monkeypatch.setattr(FakeSearch, "_asearch", held)
    in_turn = SimpleNamespace(choices=lambda sets, weights: [sets[len(sent) % len(sets)]])
    monkeypatch.setattr("web_router_gateway.execution.grants.random", in_turn)
    pool = gateway_pool(gateway, environ)
    try:
        async with rig.client(rig.app(gateway, pool=pool, grants=None)) as client:
            await send_two(client)
            environ.update(new)
            await send_two(client)
            async with asyncio.timeout(10):  # a fifth call let in would wait for an answer
                fifth = await client.post("/v1/search", json=SEARCH)
            assert refusal(fifth, 429, "lane_saturated")["details"]["scope"] == "lane"
            answer.set()
            assert [response.status_code for response in await asyncio.gather(*running)] == [200] * 4
    finally:
        answer.set()
        await asyncio.gather(*running, return_exceptions=True)
        pool.close()
    assert sent == [*old.values(), *new.values()]


async def test_reads_no_vendor_serves_run_on_a_full_lane(rig: Rig, vendor: FakeVendor) -> None:
    crawler = create_virtual_key(rig.engine, team="crawler").token
    app = rig.app(_config({"rpm": 1}))
    async with rig.client(app) as client, rig.client(app, crawler) as other:
        found = await call(client, "extract", EXTRACT)
        assert found["isError"] is False, found
        assert refused(await call(other, "extract", EXTRACT), "rate_limited")["details"]["scope"] == "lane"
        refusal(await other.get("/v1/live_data/sources", params={"provider": "vendor-a"}), 429, "rate_limited")
        assert (await other.get("/v1/me")).status_code == 200
        read = await call(client, "fetch_raw", {"handle": found["structuredContent"]["handle"]})
        assert read["isError"] is False, read
