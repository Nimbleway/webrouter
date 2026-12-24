"""Who may reach ``/mcp`` and what each key sees: its own grant's tools, its own handles, its own limits."""

from __future__ import annotations

import httpx
import pytest

from tests.fixtures.fake_provider import FakeVendor, Step
from tests.gateway.api.conftest import SET, TEAM, Rig, config, team_budget
from tests.gateway.api.test_budgets_and_retries import held_elsewhere
from tests.gateway.mcp.conftest import ACCEPT, call, listed, refused, rpc
from web_router_gateway.admin.app import build_admin_app
from web_router_gateway.auth import KeyCache, create_virtual_key
from web_router_gateway.auth.records import create_admin_key
from web_router_gateway.execution import Grant

LIST = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
PAGE = {"urls": ["https://docs.example/a"]}
SEARCH = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "search", "arguments": {"query": "q"}}}


async def test_a_key_sees_and_calls_only_the_methods_its_grant_allows(rig: Rig, vendor: FakeVendor) -> None:
    app = rig.app(grants=lambda _: Grant(SET, methods=frozenset({"search"})))
    async with rig.client(app) as client:
        assert await listed(client) == ["search", "fetch_raw"]
        for name in ("extract", "answer", "browse"):
            refused(await call(client, name, {"urls": ["https://docs.example/a"], "query": "q"}), "method_not_allowed")
    assert not vendor.ledger.calls


async def test_a_backend_outside_the_grant_is_never_called_even_by_name(rig: Rig, vendor: FakeVendor) -> None:
    app = rig.app(grants=lambda _: Grant(SET, providers=frozenset({"vendor-a"})))
    async with rig.client(app) as client:
        vendor.script("vendor-a", "search", Step.fail(503))
        refused(await call(client, "search", {"query": "q", "provider": "vendor-b"}), "provider_error")
    assert [one.provider for one in vendor.ledger.calls] == ["vendor-a"]


async def test_a_key_granted_no_method_is_shown_no_tool(rig: Rig) -> None:
    async with rig.client(rig.app(grants=lambda _: Grant(SET, methods=frozenset()))) as client:
        assert await listed(client) == []
        refused(await call(client, "fetch_raw", {"handle": "search-0001"}), "method_not_allowed")


async def test_a_handle_is_read_only_by_the_key_whose_call_returned_it(rig: Rig, vendor: FakeVendor) -> None:
    other = create_virtual_key(rig.engine, team=TEAM).token
    app = rig.app()
    async with rig.client(app) as first, rig.client(app, other) as second:
        handle = (await call(first, "extract", PAGE))["structuredContent"]["handle"]
        mine = await call(first, "fetch_raw", {"handle": handle})
        theirs = await call(second, "fetch_raw", {"handle": handle})
        assert (await call(second, "extract", PAGE))["structuredContent"]["handle"] == handle
        again = await call(first, "fetch_raw", {"handle": handle})
    assert mine["isError"] is False and mine["structuredContent"]["page"], mine
    assert "Unknown handle" in refused(theirs, "invalid_request")["message"]
    assert again["structuredContent"] == mine["structuredContent"], "the same name in another key's store is not this"


@pytest.mark.parametrize("token", [None, "wrk_not-a-real-key", "garbage"], ids=["missing", "unknown", "malformed"])
async def test_a_missing_or_wrong_key_is_refused_before_any_mcp_message_is_read(
    rig: Rig, vendor: FakeVendor, token: str | None
) -> None:
    headers = {**ACCEPT, **({"Authorization": f"Bearer {token}"} if token else {})}
    transport = httpx.ASGITransport(app=rig.app())
    async with httpx.AsyncClient(transport=transport, base_url="http://gateway") as client:
        for message in (LIST, SEARCH):
            response = await client.post("/mcp", json=message, headers=headers)
            assert response.status_code == 401 and response.json()["error"]["code"] == "invalid_key"
    assert not vendor.ledger.calls


async def test_a_spent_budget_reaches_the_client_as_a_tool_error(rig: Rig, vendor: FakeVendor) -> None:
    async with rig.client(rig.app(config(**team_budget(0.0001)))) as client:
        spent = await call(client, "search", {"query": "q"})
    assert "nothing was sent" in refused(spent, "budget_exceeded")["message"] and not vendor.ledger.calls


async def test_a_budget_held_by_another_call_is_a_tool_error_with_its_wait(rig: Rig, vendor: FakeVendor) -> None:
    gateway = config(**team_budget(0.004))
    held_elsewhere(rig, gateway, 3500)
    async with rig.client(rig.app(gateway)) as client:
        held = await call(client, "search", {"query": "q"})
    details = refused(held, "budget_temporarily_reserved")["details"]
    assert details["retryable"] is True and details["retry_after"] >= 1 and not vendor.ledger.calls


async def test_a_call_past_the_key_rate_is_a_tool_error_with_its_wait(rig: Rig, vendor: FakeVendor) -> None:
    async with rig.client(rig.app(config(limits={"key": {"rpm": 1}}))) as client:
        first = await call(client, "search", {"query": "q"})
        second = await call(client, "search", {"query": "q"})
        listing = await rpc(client, "tools/list")
    details = refused(second, "rate_limited")["details"]
    assert first["isError"] is False and details["retry_after"] >= 1 and len(vendor.ledger.calls) == 1
    assert listing["tools"], "listing tools is not a call"


async def test_the_admin_listener_serves_no_mcp(rig: Rig) -> None:
    token = create_admin_key(rig.engine, actor="ops", scopes=("keys:read",)).token
    transport = httpx.ASGITransport(app=build_admin_app(rig.engine, KeyCache(rig.engine)))
    headers = {**ACCEPT, "Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(transport=transport, base_url="http://admin") as admin:
        for path in ("/mcp", "/admin/mcp"):
            assert (await admin.post(path, json=LIST, headers=headers)).status_code == 404
    async with rig.client(rig.app()) as data:
        assert (await data.post("/admin/mcp", json=LIST, headers=ACCEPT)).status_code == 404
