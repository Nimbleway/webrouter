"""MCP tool calls bill and answer exactly as REST does: one vendor attempt, one charge, the same events."""

from __future__ import annotations

import json
from decimal import Decimal

import pytest
from sqlalchemy import text

from tests.fixtures.fake_provider import FakeVendor, Step
from tests.fixtures.fake_provider.providers import FakeExtract
from tests.gateway.api.conftest import Rig
from tests.gateway.mcp.conftest import call, listed, refused, rpc
from web_router import ExtractFailure, ExtractResponse
from web_router.types import ExtractedDocument, ExtractRequest
from web_router_gateway.api.constants import MSG_FAILURE
from web_router_gateway.api.routes import METHODS
from web_router_gateway.mcp.tools import SHAPERS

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
    ],
)
async def test_the_same_call_over_rest_and_mcp_sends_once_and_charges_alike_each_time(
    rig: Rig, vendor: FakeVendor, method: str, arguments: dict[str, object], cost: float
) -> None:
    vendor.script("vendor-a", method, Step.ok(cost), Step.ok(cost))
    async with rig.client(rig.app()) as client:
        rest = await client.post(f"/v1/{method}", json=arguments)
        mcp = await call(client, method, arguments)
    assert rest.status_code == 200 and mcp["isError"] is False, mcp
    assert [one.provider for one in vendor.ledger.calls] == ["vendor-a", "vendor-a"]
    assert Decimal(rest.headers["x-webrouter-cost-usd"]) == Decimal(mcp["_meta"]["webrouter/cost_usd"]) > 0
    charged = [row for row in spends(rig) if row[1] != "reserve"]
    assert len(charged) == 2 and charged[0] == charged[1] and charged[0][0] == method, spends(rig)
    assert attempts(rig) == 2
    assert mcp["structuredContent"]["provider"] == "vendor-a" and mcp["structuredContent"]["origin"] == "web page"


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


def test_every_rest_method_but_live_data_has_a_shape() -> None:
    """A method REST adds is served over MCP once it has a shaper here; until then it is not listed. Live data is
    served over REST only, for now."""
    assert set(METHODS) - set(SHAPERS) == {"live_data"}


async def test_live_data_called_over_mcp_is_refused_before_any_backend(rig: Rig, vendor: FakeVendor) -> None:
    async with rig.client(rig.app()) as client:
        refused(await call(client, "live_data", {"source": "books_pdp", "inputs": {}}), "method_not_allowed")
    assert not vendor.ledger.calls and not spends(rig)


async def test_the_list_names_each_method_and_fetch_raw_with_no_raw_switch(rig: Rig) -> None:
    async with rig.client(rig.app()) as client:
        assert await listed(client) == ["search", "extract", "answer", "fetch_raw"]
        tools = (await rpc(client, "tools/list"))["tools"]
    assert all("include_raw" not in tool["inputSchema"]["properties"] for tool in tools)
    assert {"query", "provider"} <= set(tools[0]["inputSchema"]["properties"])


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
        result = await call(
            client, "extract", {"urls": ["https://docs.example/a", failure.url], "provider": "vendor-a"}
        )
        raw = await call(client, "fetch_raw", {"handle": result["structuredContent"]["handle"]})
    assert result["isError"] is False and BACKEND_TEXT not in json.dumps(result)
    assert MSG_FAILURE.format(kind="upstream") in json.dumps(result["structuredContent"])
    assert "kept no raw payload" in refused(raw, "invalid_request")["message"]
