"""A real MCP client drives a real Chromium through ``up``: the fake is only Steel's API (:mod:`.fake_steel`)."""

from __future__ import annotations

import base64
import json
import signal
import subprocess
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path
from typing import Any, NamedTuple

import pytest
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

from mcp import ClientSession
from tests.gateway.server.conftest import _reservation_states
from tests.gateway.server.fake_steel import API_VARIABLE, FakeSteel
from tests.gateway.server.test_up import STARTUP_SECONDS, _env, _start, _wait_ready
from web_router.exceptions import ConfigurationError
from web_router.providers.local import find_browser
from web_router_gateway.auth import create_virtual_key
from web_router_gateway.config import load_config
from web_router_gateway.storage.store import open_store

SECRET = "test-steel-key-e2e"
GATEWAY_YAML = """\
credentials: [{ id: steel, vendor: steel, values: { api_key: "env:GW_TEST_STEEL_KEY" } }]
credential_sets: [{ id: shared, members: [steel] }]
teams: [{ id: research }]
policy: { default: { methods: [browser], allow_private_networks: true } }
browser: { enabled: true, vendors: [steel] }
"""


def _chromium() -> bool:
    try:
        return bool(find_browser())
    except ConfigurationError:
        return False


pytestmark = [
    pytest.mark.browser,
    pytest.mark.skipif(not _chromium(), reason="needs a Chromium-family browser"),
]


class Up(NamedTuple):
    steel: FakeSteel
    env: dict[str, str]
    process: subprocess.Popen[str]
    token: str


@pytest.fixture
def up(tmp_path: Path) -> Iterator[Up]:
    steel, path = FakeSteel(), tmp_path / "gateway.yaml"
    path.write_text(GATEWAY_YAML, encoding="utf-8")
    named = {"WEB_ROUTER_GATEWAY_CONFIG": str(path), "GW_TEST_STEEL_KEY": SECRET, API_VARIABLE: steel.url}
    env = _env(tmp_path / "data", **named)
    config = load_config(str(path)).config.model_copy(update={"data_dir": str(tmp_path / "data")})
    with open_store(config, migrate_schema=True) as store:
        token = create_virtual_key(store.engine, team="research").token
    process = _start(env, "tests.gateway.server.fake_steel")
    try:
        _wait_ready(env, process)
        yield Up(steel, env, process, token)
    finally:
        process.kill()
        process.communicate()
        steel.stop()


def _stop(up: Up) -> str:
    """Stop ``up`` as an operator does, which frees its SQLite store to be read; return what it logged."""
    up.process.send_signal(signal.SIGTERM)
    logged = "".join(part or "" for part in up.process.communicate(timeout=STARTUP_SECONDS))
    assert up.process.returncode == 0, logged
    return logged


def _ref(tree: str, needle: str) -> str:
    line = next(line for line in tree.splitlines() if needle in line and "[ref=" in line)
    return line.split("[ref=", 1)[1].split("]", 1)[0]


async def test_an_mcp_client_drives_a_browser_and_sees_none_of_its_secrets(up: Up) -> None:
    seen: list[str] = []
    client = create_mcp_http_client(headers={"Authorization": f"Bearer {up.token}"})
    transport = streamable_http_client(f"http://127.0.0.1:{up.env['WEB_ROUTER_GATEWAY_PORT']}/mcp", http_client=client)
    async with client, transport as (read, write), ClientSession(read, write) as mcp:
        await mcp.initialize()

        async def run(tool: str, *, fails: bool = False, **arguments: Any) -> Any:
            result = await mcp.call_tool(f"browser_{tool}", arguments)
            seen.append(result.model_dump_json())
            assert bool(result.is_error) is fails, result
            return result

        session = json.loads((await run("open")).content[0].text)["session_id"]
        went = await run("goto", session_id=session, url=f"{up.steel.url}/pages/actions.html")
        assert went.structured_content["title"] == "Page actions"
        tree = (await run("snapshot", session_id=session)).content[1].text
        await run("type", session_id=session, text="gateway", ref=_ref(tree, 'textbox "Search"'), submit=True)
        typed = await run("read", session_id=session)
        assert "submitted:gateway" in typed.structured_content["documents"][0]["content"]
        await run("click", session_id=session, ref=_ref(tree, 'button "Count"'))
        await run("press", session_id=session, key="Escape")
        pressed = await run("read", session_id=session)
        assert "pressed:Escape" in pressed.structured_content["documents"][0]["content"]
        shot = await run("screenshot", session_id=session)
        assert base64.b64decode(shot.content[1].data).startswith(b"\x89PNG")
        own_socket = up.steel.cdp_urls[0].replace("ws://", "http://").split("/devtools")[0] + "/json/version"
        denied = await run("goto", session_id=session, url=own_socket, fails=True)
        assert "debugging endpoint" in denied.content[0].text
        await _refuses_values_its_schema_rules_out(run, session)
        await run("close", session_id=session)
    assert up.steel.opens == [{"timeout": 600_000, "solveCaptcha": False}] and not up.steel.running
    seen.append(_stop(up))
    assert _reservation_states(up.env) == ["settled"]
    assert not [one for one in (SECRET, "steel-session", *up.steel.cdp_urls, "ws://") if one in "".join(seen)]


async def _refuses_values_its_schema_rules_out(run: Callable[..., Awaitable[Any]], session: str) -> None:
    before = (await run("read", session_id=session)).structured_content["documents"]
    elsewhere = {"session_id": session, "url": "about:blank"}
    for tool, arguments, says in (
        ("goto", {**elsewhere, "timeout": 0}, "timeout must be a positive number"),
        ("goto", {**elsewhere, "wait_until": "bogus"}, "wait_until: expected one of"),
        ("read", {"session_id": session, "format": "xml"}, "'text' or 'html', not 'xml'"),
    ):
        error = json.loads((await run(tool, fails=True, **arguments)).content[0].text)["error"]
        assert error["code"] == "invalid_request" and says in error["message"], error
    assert (await run("read", session_id=session)).structured_content["documents"] == before


async def test_a_stop_releases_the_open_session_and_settles_it(up: Up) -> None:
    client = create_mcp_http_client(headers={"Authorization": f"Bearer {up.token}"})
    transport = streamable_http_client(f"http://127.0.0.1:{up.env['WEB_ROUTER_GATEWAY_PORT']}/mcp", http_client=client)
    async with client, transport as (read, write), ClientSession(read, write) as mcp:
        await mcp.initialize()
        assert not (await mcp.call_tool("browser_open", {})).is_error
    assert up.steel.running
    _stop(up)
    assert not up.steel.running
    assert _reservation_states(up.env) == ["settled"]
