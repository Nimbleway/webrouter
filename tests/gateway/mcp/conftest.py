"""``/mcp`` over the REST rig: the same store, pool, keys and fake vendor, spoken to as an MCP client does."""

from __future__ import annotations

import json
from typing import Any

import httpx

from tests.gateway.api.conftest import dns, rig, vendor  # noqa: F401  (the REST rig's fixtures)

ACCEPT = {"Accept": "application/json, text/event-stream"}
INITIALIZE = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}}


async def rpc(client: httpx.AsyncClient, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    """One JSON-RPC request to ``/mcp``; its ``result``, asserting the transport answered 200 without an error."""
    message: dict[str, Any] = {"jsonrpc": "2.0", "id": 1, "method": method, **({"params": params} if params else {})}
    response = await client.post("/mcp", json=message, headers=ACCEPT)
    assert response.status_code == 200, response.text
    answer = response.json()
    assert "error" not in answer, answer
    result: dict[str, Any] = answer["result"]
    return result


async def listed(client: httpx.AsyncClient) -> list[str]:
    return [tool["name"] for tool in (await rpc(client, "tools/list"))["tools"]]


async def call(client: httpx.AsyncClient, name: str, arguments: dict[str, Any], **meta: Any) -> dict[str, Any]:
    params: dict[str, Any] = {"name": name, "arguments": arguments, **({"_meta": meta} if meta else {})}
    return await rpc(client, "tools/call", params)


def refused(result: dict[str, Any], code: str) -> dict[str, Any]:
    """The REST error a tool error carries, asserting its code."""
    assert result["isError"] is True, result
    error: dict[str, Any] = json.loads(result["content"][0]["text"])["error"]
    assert error["code"] == code, error
    return error
