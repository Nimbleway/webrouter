"""``up`` serves ``/mcp`` on its data listener: the MCP SDK's own client lists and calls tools with a virtual key."""

from __future__ import annotations

import json
import signal
import threading
from pathlib import Path

import httpx
import pytest
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

from mcp import ClientSession
from tests.gateway.server.conftest import Up, _reservation_states, _try, _wait_for
from tests.gateway.server.fake_up import ANSWERED, SLOW, SLOW_SECONDS, STARTED_VARIABLE
from tests.gateway.server.test_up import STARTUP_SECONDS
from tests.gateway.server.test_up_rest import CUT_OFF, STALLED


def _url(serving: Up) -> str:
    return f"http://127.0.0.1:{serving.env['WEB_ROUTER_GATEWAY_PORT']}/mcp"


async def test_an_mcp_client_lists_and_calls_the_tools_with_a_virtual_key(serving: Up) -> None:
    client = create_mcp_http_client(headers={"Authorization": f"Bearer {serving.token}"})
    transport = streamable_http_client(_url(serving), http_client=client)
    async with client, transport as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        names = [tool.name for tool in (await session.list_tools()).tools]
        result = await session.call_tool("search", {"query": "q"})
    assert names == ["search", "extract", "answer", "live_data", "live_data_sources", "live_data_source", "fetch_raw"]
    assert not result.is_error and result.structured_content is not None
    assert result.structured_content["results"][0]["url"].startswith("https://vendor-a.")


def test_mcp_without_a_key_is_refused_by_up(serving: Up) -> None:
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    reply = httpx.post(_url(serving), json=message, headers={"Accept": "application/json, text/event-stream"})
    assert reply.status_code == 401 and json.loads(reply.text)["error"]["code"] == "invalid_key", reply.text


def _slow_call(serving: Up, timeout: float) -> httpx.Response:
    arguments = {"query": SLOW}
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "search", "arguments": arguments}}
    headers = {"Accept": "application/json, text/event-stream", "Authorization": f"Bearer {serving.token}"}
    return httpx.post(_url(serving), json=message, headers=headers, timeout=timeout)


@pytest.mark.parametrize(("stop_env", "state"), [(CUT_OFF, "settled"), (STALLED, "released")], ids=["sent", "unsent"])
def test_an_mcp_call_cut_off_at_stop_is_told_so_and_settled(serving: Up, stop_env: dict[str, str], state: str) -> None:
    """As over REST: a call still in flight past the stop's grace is cut off and told so; one that sent is
    charged, and one cut off before its hold landed gives it back."""
    replies: list[httpx.Response | Exception] = []
    caller = threading.Thread(target=lambda: replies.append(_try(lambda: _slow_call(serving, SLOW_SECONDS * 5))))
    caller.start()
    _wait_for(Path(serving.env[STARTED_VARIABLE]))
    serving.process.send_signal(signal.SIGTERM)
    caller.join(timeout=STARTUP_SECONDS)
    assert serving.process.wait(timeout=STARTUP_SECONDS) == 0
    reply = replies[0]
    assert isinstance(reply, httpx.Response) and reply.status_code == 503, reply
    assert reply.json()["error"]["code"] == "gateway_stopping", reply.text
    assert _reservation_states(serving.env) == [state]


def test_an_mcp_caller_that_hangs_up_leaves_its_call_to_finish_and_settle(serving: Up) -> None:
    with pytest.raises(httpx.ReadTimeout):
        _slow_call(serving, SLOW_SECONDS / 4)
    serving.process.send_signal(signal.SIGTERM)  # the grace outlasts the call, so it is not cut off
    assert serving.process.wait(timeout=STARTUP_SECONDS) == 0
    assert Path(serving.env[STARTED_VARIABLE]).read_text(encoding="utf-8") == ANSWERED
    assert _reservation_states(serving.env) == ["settled"]
