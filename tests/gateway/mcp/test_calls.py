"""MCP tool calls bill and answer exactly as REST does: one vendor attempt, one charge, the same events."""

from __future__ import annotations

import json
from decimal import Decimal

import pytest
from sqlalchemy import text

from tests.fixtures.fake_provider import FakeVendor, Step
from tests.fixtures.fake_provider.providers import FakeExtract
from tests.gateway.api.conftest import Rig
from tests.gateway.api.test_live_data import RUN
from tests.gateway.mcp.conftest import call, listed, refused, rpc
from web_router import ExtractFailure, ExtractResponse
from web_router.types import ExtractedDocument, ExtractRequest
from web_router_gateway.api.constants import MSG_FAILURE
from web_router_gateway.mcp.constants import MSG_PROVIDER_IGNORED

BACKEND_TEXT = "backend-text-7a91"


def spends(rig: Rig) -> list[tuple[str, str, int]]:
    with rig.engine.connect() as connection:
        rows = connection.execute(text("SELECT method, kind, amount_micros FROM spend_events ORDER BY occurred_at_ms"))
        return [(row.method, row.kind, row.amount_micros) for row in rows]


def attempts(rig: Rig) -> int:
    with rig.engine.connect() as connection:
        return int(connection.execute(text("SELECT COUNT(*) FROM attempt_events")).scalar_one())


@pytest.mark.parametrize(
    ("method", "arguments", "cost"),
    [
        ("search", {"query": "q"}, 0.0015),
        ("extract", {"urls": ["https://docs.example/a"]}, 0.002),
        ("answer", {"query": "q"}, 0.0035),
        ("live_data", RUN, 0.002),
    ],
)
async def test_the_same_call_over_rest_and_mcp_sends_once_and_charges_alike_each_time(
    rig: Rig, vendor: FakeVendor, method: str, arguments: dict[str, object], cost: float
) -> None:
    served = arguments.get("provider", "vendor-a")
    vendor.script(served, method, Step.ok(cost), Step.ok(cost))
    async with rig.client(rig.app()) as client:
        rest = await client.post(f"/v1/{method}", json=arguments)
        mcp = await call(client, method, arguments)
    assert rest.status_code == 200 and mcp["isError"] is False, mcp
    assert [one.provider for one in vendor.ledger.calls] == [served, served]
    assert Decimal(rest.headers["x-webrouter-cost-usd"]) == Decimal(mcp["_meta"]["webrouter/cost_usd"]) > 0
    charged = [row for row in spends(rig) if row[1] != "reserve"]
    assert len(charged) == 2 and charged[0] == charged[1] and charged[0][0] == method, spends(rig)
    assert attempts(rig) == 2
    assert mcp["_meta"]["webrouter/provider"] == served and "provider" not in mcp["structuredContent"]
    assert mcp["structuredContent"]["origin"] == "web page"
    assert MSG_PROVIDER_IGNORED not in json.dumps(mcp), "live data's provider is the caller's choice, and it is used"


async def test_one_retry_key_in_the_call_metadata_runs_the_call_once(rig: Rig, vendor: FakeVendor) -> None:
    vendor.script("vendor-a", "search", Step.ok(0.001))
    async with rig.client(rig.app()) as client:
        first = await call(client, "search", {"query": "q"}, idempotency_key="mcp-1")
        again = await call(client, "search", {"query": "q"}, idempotency_key="mcp-1")
        odd = await call(client, "search", {"query": "q"}, idempotency_key=7)
    assert first["isError"] is False and len(vendor.ledger.calls) == 1
    assert refused(again, "already_completed")["details"]["status_url"].startswith("/v1/requests/")
    refused(odd, "invalid_request")


async def test_bad_arguments_are_refused_as_rest_refuses_the_body(rig: Rig, vendor: FakeVendor) -> None:
    async with rig.client(rig.app()) as client:
        empty = await call(client, "search", {})
        unknown = await call(client, "search", {"query": "q", "colour": "red"})
    assert refused(empty, "invalid_request")["details"]["errors"]
    refused(unknown, "invalid_request")
    assert not vendor.ledger.calls


async def test_a_live_data_input_naming_a_private_url_is_refused_on_both_paths(rig: Rig, vendor: FakeVendor) -> None:
    run = {**RUN, "inputs": {"q": "see http://127.0.0.1/admin"}}
    async with rig.client(rig.app()) as client:
        rest = await client.post("/v1/live_data", json=run)
        mcp = await call(client, "live_data", run)
    assert refused(mcp, rest.json()["error"]["code"]) and rest.status_code in (400, 403)
    assert not vendor.ledger.calls and not spends(rig)


async def test_the_list_names_each_method_and_fetch_raw_with_no_raw_switch(rig: Rig) -> None:
    async with rig.client(rig.app()) as client:
        catalogue = ["live_data_sources", "live_data_source"]
        assert await listed(client) == ["search", "extract", "answer", "live_data", *catalogue, "fetch_raw"]
        tools = (await rpc(client, "tools/list"))["tools"]
    assert all("include_raw" not in tool["inputSchema"]["properties"] for tool in tools)


async def test_a_failed_urls_backend_text_and_raw_payload_never_reach_the_client(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    failure = ExtractFailure(url="https://docs.example/b", error=BACKEND_TEXT, kind="upstream")

    async def one_failed(self: FakeExtract, request: ExtractRequest, urls: list[str]) -> ExtractResponse:
        documents = [ExtractedDocument(url=url, content="page") for url in urls if url != failure.url]
        failures = [failure for url in urls if url == failure.url]
        return ExtractResponse(provider="vendor-a", documents=documents, failures=failures, raw=[{"e": BACKEND_TEXT}])

    monkeypatch.setattr(FakeExtract, "_aextract", one_failed)
    async with rig.client(rig.app()) as client:
        result = await call(client, "extract", {"urls": ["https://docs.example/a", failure.url]})
        raw = await call(client, "fetch_raw", {"handle": result["structuredContent"]["handle"]})
    assert result["isError"] is False and BACKEND_TEXT not in json.dumps(result)
    assert MSG_FAILURE.format(kind="upstream") in json.dumps(result["structuredContent"])
    assert "kept no raw payload" in refused(raw, "invalid_request")["message"]
