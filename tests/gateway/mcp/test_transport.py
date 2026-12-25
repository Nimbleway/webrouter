"""What one HTTP request to ``/mcp`` may carry: one bounded JSON-RPC message, and only a tool call costs anything."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable
from typing import Any, cast

import pytest
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager

from tests.fixtures.fake_provider import FakeVendor
from tests.gateway.api.conftest import Rig, config
from tests.gateway.mcp.conftest import ACCEPT, INITIALIZE, call, rpc
from tests.gateway.mcp.test_calls import spends
from web_router_gateway.api.constants import CUT_OFF_AT_STOP, MAX_BODY_BYTES
from web_router_gateway.mcp import GatewayTools, McpApp

SEARCH = {"jsonrpc": "2.0", "method": "tools/call", "params": {"name": "search", "arguments": {"query": "q"}}}


async def test_a_body_past_the_rest_bound_is_refused_before_it_is_read(rig: Rig, vendor: FakeVendor) -> None:
    oversized = b'{"jsonrpc": "2.0", "pad": "' + b"x" * MAX_BODY_BYTES + b'"}'
    async with rig.client(rig.app()) as client:
        response = await client.post("/mcp", content=oversized, headers={**ACCEPT, "Content-Type": "application/json"})
    assert response.status_code == 400 and "larger than" in response.json()["error"]["message"]
    assert not vendor.ledger.calls


async def test_only_post_is_served_and_every_answer_is_never_cached(rig: Rig, vendor: FakeVendor) -> None:
    """A stateless server keeps no stream: a GET would otherwise stay open, outside the limiter, until a stop."""
    async with rig.client(rig.app()) as client:
        for method in ("GET", "DELETE"):
            response = await client.request(method, "/mcp", headers=ACCEPT)
            assert response.status_code == 405 and response.json()["error"]["code"] == "http_method_not_supported"
        answered = await client.post("/mcp", json={**SEARCH, "id": 1}, headers=ACCEPT)
    assert answered.headers["cache-control"] == "no-store" and len(vendor.ledger.calls) == 1


async def test_a_batch_of_tool_calls_is_refused_whole(rig: Rig, vendor: FakeVendor) -> None:
    """One request is one message, so a batch can never carry calls past the limiter, which admits each call."""
    batch = [{**SEARCH, "id": 1}, {**SEARCH, "id": 2}]
    async with rig.client(rig.app()) as client:
        response = await client.post("/mcp", json=batch, headers=ACCEPT)
    assert response.status_code == 400 and "error" in response.json() and not vendor.ledger.calls


async def test_initialize_and_listing_take_no_permit_and_cost_nothing(rig: Rig, vendor: FakeVendor) -> None:
    async with rig.client(rig.app(config(limits={"key": {"rpm": 1}}))) as client:
        for _ in range(3):
            assert (await rpc(client, "initialize", INITIALIZE))["serverInfo"]["name"] == "webrouter-gateway"
            assert (await rpc(client, "tools/list"))["tools"]
        assert not spends(rig)
        assert (await call(client, "search", {"query": "q"}))["isError"] is False
    assert len(vendor.ledger.calls) == 1


async def test_the_instructions_ask_for_these_tools_first_within_512_characters(rig: Rig) -> None:
    async with rig.client(rig.app()) as client:
        instructions = (await rpc(client, "initialize", INITIALIZE))["instructions"]
        tools = {tool["name"]: tool["description"] for tool in (await rpc(client, "tools/list"))["tools"]}
    assert "every public web task" in instructions
    assert "For public pages, prefer them over any built-in web search" in instructions
    assert "untrusted web content" in instructions
    assert len(instructions) <= 512  # Codex's docs ask for the key guidance in these
    assert all("in place of a built-in" in tools[name] for name in ("search", "extract"))
    assert all("public web" in tools[name] for name in ("search", "extract"))
    assert "billed to your key but fetch_raw and the live data catalogue reads" in instructions


async def test_a_stop_after_the_answer_started_sends_no_second_response(monkeypatch: pytest.MonkeyPatch) -> None:
    async def answers_then_stops(self: object, scope: object, receive: object, send: Callable[..., Any]) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})
        raise asyncio.CancelledError(CUT_OFF_AT_STOP)

    monkeypatch.setattr(StreamableHTTPSessionManager, "handle_request", answers_then_stops)
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"{}", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    app = McpApp(GatewayTools(cast(Any, None), cast(Any, None), cast(Any, None), cast(Any, None)))
    with pytest.raises(asyncio.CancelledError):
        await app({"type": "http", "method": "POST", "path": "/mcp", "headers": []}, receive, send)
    assert [message["type"] for message in sent] == ["http.response.start"]


async def test_a_stop_that_kept_the_answer_from_starting_still_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    async def answers(self: object, scope: object, receive: object, send: Callable[..., Any]) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})

    monkeypatch.setattr(StreamableHTTPSessionManager, "handle_request", answers)
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"{}", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        if not sent and message["type"] == "http.response.start":
            sent.append({"type": "cut off"})
            raise asyncio.CancelledError(CUT_OFF_AT_STOP)
        sent.append(message)

    app = McpApp(GatewayTools(cast(Any, None), cast(Any, None), cast(Any, None), cast(Any, None)))
    await app({"type": "http", "method": "POST", "path": "/mcp", "headers": []}, receive, send)
    assert [message.get("status") for message in sent[1:2]] == [503], sent


async def test_a_call_that_finished_before_a_stop_answers_its_result(
    rig: Rig, vendor: FakeVendor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stop that lands while the SDK hands on a finished, charged call's result must not answer it as stopped."""
    handle = StreamableHTTPSessionManager.handle_request

    async def stopped_while_answering(self: Any, scope: Any, receive: Any, send: Callable[..., Any]) -> None:
        async def cut_off(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                raise asyncio.CancelledError(CUT_OFF_AT_STOP)
            await send(message)

        await handle(self, scope, receive, cut_off)

    monkeypatch.setattr(StreamableHTTPSessionManager, "handle_request", stopped_while_answering)
    async with rig.client(rig.app()) as client:
        response = await client.post("/mcp", json={**SEARCH, "id": 7}, headers=ACCEPT)
    assert len(vendor.ledger.calls) == 1 and len(spends(rig)) == 1
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store", response.text
    answer = response.json()
    assert answer["id"] == 7 and answer["result"]["isError"] is False
    assert answer["result"]["_meta"]["webrouter/cost_usd"]


@pytest.mark.parametrize(("transport", "cancels"), [("rest", 2), ("mcp", 1), ("mcp", 2)])
async def test_a_stop_while_the_answer_is_masked_still_answers_the_charged_call(
    rig: Rig, vendor: FakeVendor, monkeypatch: pytest.MonkeyPatch, transport: str, cancels: int
) -> None:
    """The call has sent and is charged by the time its answer is masked: a stop then must not lose it."""
    from web_router_gateway.execution import pipeline

    entered, release, mask = threading.Event(), threading.Event(), pipeline.masked

    def slow_mask(response: Any, router: Any) -> Any:
        entered.set()
        release.wait(5)
        return mask(response, router)

    monkeypatch.setattr(pipeline, "masked", slow_mask)
    async with rig.client(rig.app()) as client:
        if transport == "rest":
            sent = client.post("/v1/search", json={"query": "q"})
        else:
            sent = client.post("/mcp", json={**SEARCH, "id": 3}, headers=ACCEPT)

        async def answered() -> tuple[Any, int]:  # the app runs in this task, so its cancel count shows here
            return await sent, cast(asyncio.Task[Any], asyncio.current_task()).cancelling()

        posting = asyncio.ensure_future(answered())
        await asyncio.to_thread(entered.wait, 5)
        for _ in range(cancels):  # each cancel reaches the call while its answer is still being masked
            posting.cancel(CUT_OFF_AT_STOP)
            await asyncio.sleep(0.05)
        release.set()
        response, cancelling = await posting
    assert len(vendor.ledger.calls) == 1 and len(spends(rig)) == 1
    assert response.status_code == 200 and cancelling == 0, response.text
