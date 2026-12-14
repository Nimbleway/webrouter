"""Exercise saved-profile discovery and crash recovery over the real MCP transport."""

from __future__ import annotations

import os
import sys
import textwrap
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from mcp.client.stdio import stdio_client

from mcp import ClientSession, StdioServerParameters
from web_router.constants import MCP_TOOL_BROWSER_CLOSE, MCP_TOOL_BROWSER_OPEN
from web_router.constants_mcp_profiles import ENV_MCP_BROWSER_PROFILE_ALIASES


@asynccontextmanager
async def _server(home: Path, executable: Path, *, aliases: str) -> AsyncIterator[ClientSession]:
    env = {
        "HOME": str(home),
        "USERPROFILE": str(home),
        "CHROME_PATH": str(executable),
        "PYTHONPATH": str(Path(__file__).resolve().parents[2] / "src"),
        "WEB_ROUTER_MCP_TOOLS": "browser_open,browser_close",
        ENV_MCP_BROWSER_PROFILE_ALIASES: aliases,
    }
    params = StdioServerParameters(command=sys.executable, args=["-m", "web_router.mcp"], cwd=str(home), env=env)
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        yield session


@pytest.fixture
def slow_browser(tmp_path: Path) -> Path:
    executable = tmp_path / "fixture-chromium"
    program = textwrap.dedent(r"""
        import signal
        import socket
        import sys
        import time
        from pathlib import Path

        slow = Path(__file__).with_name("slow").exists()
        if slow:
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            if slow:
                listener.listen()
            arg = next(arg for arg in sys.argv if arg.startswith("--user-data-dir="))
            profile = Path(arg.split("=", 1)[1])
            profile.mkdir(parents=True, exist_ok=True)
            endpoint = f"{listener.getsockname()[1]}\n/devtools/browser/synthetic\n"
            (profile / "DevToolsActivePort").write_text(endpoint)
            time.sleep(60)
    """)
    executable.write_text(f"#!{sys.executable}\n{program}", encoding="utf-8")
    executable.chmod(0o700)
    return executable


@pytest.mark.skipif(os.name != "posix", reason="the synthetic Chromium executable uses POSIX signals")
async def test_stdio_disconnect_allows_a_new_server_to_reopen_the_saved_profile(
    tmp_path: Path, slow_browser: Path
) -> None:
    lock = tmp_path / ".web-router-browser-profiles" / "fixture" / ".in-use"
    aliases = '{"pilot":"fixture"}'
    slow = tmp_path / "slow"
    slow.touch()
    async with _server(tmp_path, slow_browser, aliases=aliases) as first:
        tool = next(tool for tool in (await first.list_tools()).tools if tool.name == MCP_TOOL_BROWSER_OPEN)
        assert tool.input_schema["properties"]["profile_alias"]["enum"] == ["pilot"]
        opened = await first.call_tool(MCP_TOOL_BROWSER_OPEN, {"profile_alias": "pilot"})
        assert not opened.is_error
        assert lock.is_dir()
        # Close stdin with Chrome still running and exceeding the client's graceful shutdown window.

    assert lock.is_dir()
    slow.unlink()
    async with _server(tmp_path, slow_browser, aliases=aliases) as second:
        opened = await second.call_tool(MCP_TOOL_BROWSER_OPEN, {"profile_alias": "pilot"})
        assert not opened.is_error, opened.content
        assert opened.structured_content is not None
        handle = opened.structured_content["session_id"]
        assert not (await second.call_tool(MCP_TOOL_BROWSER_CLOSE, {"session_id": handle})).is_error
    assert not lock.exists()


async def test_unconfigured_stdio_omits_the_alias(tmp_path: Path) -> None:
    async with _server(tmp_path, tmp_path / "unused", aliases="{}") as session:
        tool = next(tool for tool in (await session.list_tools()).tools if tool.name == MCP_TOOL_BROWSER_OPEN)
        assert "profile_alias" not in tool.input_schema["properties"]
