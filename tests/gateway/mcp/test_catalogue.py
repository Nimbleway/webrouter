"""The live data catalogue over MCP: ``live_data_sources`` and ``live_data_source``, free and behind the grant."""

from __future__ import annotations

import json
import threading
from typing import Any

import pytest

from tests.fixtures.fake_provider import FakeVendor
from tests.fixtures.fake_provider.live_data import PARTIAL_OFFSET, SOURCE, VENDOR_WORDS, FakeLiveData
from tests.gateway.api.conftest import SET, TEAM, Rig, config
from tests.gateway.api.test_live_data import recorded
from tests.gateway.mcp.conftest import call, listed, refused
from web_router.constants import MCP_MSG_SAMPLES_OMITTED
from web_router.mcp.shaping import result_budget
from web_router.types_live_data_source import LiveDataSample, LiveDataSource
from web_router_gateway import mcp
from web_router_gateway.api.constants import MSG_PART_UNANSWERED
from web_router_gateway.auth import create_virtual_key
from web_router_gateway.execution import Grant
from web_router_gateway.mcp import GatewayTools, catalogue
from web_router_gateway.mcp.constants import MSG_UNKEPT
from web_router_gateway.mcp.handles import KeyHandles
from web_router_gateway.mcp.raw import FETCH_RAW_TAIL

PAGE = ("live_data_sources", {"provider": "vendor-a", "limit": 5, "offset": 2})
ONE = ("live_data_source", {"name": SOURCE, "provider": "vendor-b"})


@pytest.mark.parametrize("tool", [PAGE, ONE])
async def test_a_read_is_free_and_its_payload_kept_for_fetch_raw(
    rig: Rig, vendor: FakeVendor, tool: tuple[str, dict[str, Any]]
) -> None:
    async with rig.client(rig.app()) as client:
        result = await call(client, *tool)
        raw = await call(client, "fetch_raw", {"handle": result["structuredContent"]["handle"]})
    found = result["structuredContent"]
    assert not result["isError"] and found["provider"] == tool[1]["provider"]
    assert [row["name"] for row in found["sources"]] == [SOURCE] if tool is PAGE else found["source"]["name"] == SOURCE
    assert not raw["isError"] and json.loads(raw["structuredContent"]["page"])
    subject = "5:2" if tool is PAGE else SOURCE
    assert [(one.provider, one.subject) for one in vendor.ledger.calls] == [(tool[1]["provider"], subject)]
    assert recorded(rig) == ([], []) and "webrouter/cost_usd" not in (result.get("_meta") or {})


async def test_a_key_without_live_data_sees_no_catalogue_and_is_refused_it(rig: Rig, vendor: FakeVendor) -> None:
    async with rig.client(rig.app(grants=lambda _: Grant(SET, methods=frozenset({"search"})))) as client:
        assert await listed(client) == ["search", "fetch_raw"]
        for tool in (PAGE, ONE, ("live_data_sources", {})):  # an unlisted tool shows no schema in its refusal
            refused(await call(client, *tool), "method_not_allowed")
    assert not vendor.ledger.calls


async def test_a_vendor_outside_the_grant_is_never_asked(rig: Rig, vendor: FakeVendor) -> None:
    async with rig.client(rig.app(grants=lambda _: Grant(SET, providers=frozenset({"vendor-a"})))) as client:
        refused(await call(client, *ONE), "vendor_not_allowed")
    assert not vendor.ledger.calls


@pytest.mark.parametrize(
    "tool",
    [
        ("live_data_sources", {"provider": "auto"}),
        ("live_data_sources", {}),
        ("live_data_sources", {"provider": "vendor-a", "limit": 0}),
        ("live_data_sources", {"provider": "vendor-a", "include_raw": True}),
        ("live_data_source", {"provider": "vendor-a", "name": SOURCE, "include_raw": True}),
        ("live_data_source", {"provider": "vendor-a", "name": ""}),
    ],
)
async def test_bad_arguments_are_refused_before_any_backend(
    rig: Rig, vendor: FakeVendor, tool: tuple[str, dict[str, Any]]
) -> None:
    async with rig.client(rig.app()) as client:
        refused(await call(client, *tool), "invalid_request")
    assert not vendor.ledger.calls


@pytest.mark.parametrize("offset", [PARTIAL_OFFSET, 0])
async def test_a_cut_listing_points_at_fetch_raw_only_while_every_part_answered(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, offset: int
) -> None:
    sample = LiveDataSample(input={"q": "x" * 10_000})  # too large for its row, so the note says where it went
    big = LiveDataSource(provider="vendor-a", name=SOURCE, description="d" * 20_000, samples=[sample], raw={})
    monkeypatch.setattr(FakeLiveData, "_source", lambda _: big)
    async with rig.client(rig.app()) as client:
        result = await call(client, "live_data_sources", {"provider": "vendor-a", "offset": offset})
        found = result["structuredContent"]
        read = await call(client, "fetch_raw", {"handle": found["handle"]})
    if offset == 0:  # every part answered: the library's own note, pointing at the payload kept
        assert found["note"].endswith(MCP_MSG_SAMPLES_OMITTED.format(count=1, handle=found["handle"]))
        assert FETCH_RAW_TAIL in found["note"] and not read["isError"]
        return
    refused(read, "invalid_request")
    assert len(result["content"][0]["text"]) <= result_budget("live_data_sources"), "the longer ending is counted"
    assert found["failures"] == {"part-b": MSG_PART_UNANSWERED} and VENDOR_WORDS not in json.dumps(result)
    assert found["note"].endswith(MSG_UNKEPT["withheld"]) and "fetch_raw" not in found["note"], found["note"]


async def test_a_read_counts_against_the_keys_rate_limit(rig: Rig, vendor: FakeVendor) -> None:
    async with rig.client(rig.app(config(limits={"key": {"rpm": 1}}))) as client:
        assert not (await call(client, *ONE))["isError"]
        refused(await call(client, *ONE), "rate_limited")
    assert len(vendor.ledger.calls) == 1


async def test_a_listing_is_shaped_off_the_event_loop(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    threads: list[threading.Thread] = []
    shape = catalogue.shape_live_data_sources

    def seen(*args: Any, **kwargs: Any) -> Any:
        threads.append(threading.current_thread())
        return shape(*args, **kwargs)

    monkeypatch.setattr(catalogue, "shape_live_data_sources", seen)
    async with rig.client(rig.app()) as client:
        assert not (await call(client, *PAGE))["isError"]
    assert len(threads) == 1 and threading.main_thread() not in threads  # a full catalogue can be large


async def test_a_key_flooding_catalogue_reads_leaves_another_keys_paid_result_readable(
    rig: Rig, vendor: FakeVendor, monkeypatch: pytest.MonkeyPatch
) -> None:
    def small(executor: Any, grants: Any, rule: Any, limiter: Any) -> GatewayTools:  # one flood would empty one store
        return GatewayTools(executor, grants, rule, limiter, KeyHandles(records=3), KeyHandles(records=2))

    monkeypatch.setattr(mcp, "GatewayTools", small)  # as the data app imports it
    app = rig.app()
    async with rig.client(app) as payer, rig.client(app, create_virtual_key(rig.engine, team=TEAM).token) as flooder:
        paid = (await call(payer, "extract", {"urls": ["https://docs.example/a"]}))["structuredContent"]["handle"]
        for _ in range(5):
            assert not (await call(flooder, *PAGE))["isError"]
        assert not (await call(payer, "fetch_raw", {"handle": paid}))["isError"]
        refused(await call(flooder, "fetch_raw", {"handle": paid}), "invalid_request")  # never another key's
