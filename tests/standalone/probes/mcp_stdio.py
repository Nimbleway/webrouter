"""The local stdio MCP server from the ``mcp`` extra: start it, complete the handshake and make calls that stay local.

Spawns the installed ``web-router-mcp`` entry point with this process's (already scrubbed) environment,
lists its tools, calls ``budget_status`` and reads the capabilities resource. Prints one JSON object.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

from _shared import emit, environment
from mcp.client.stdio import stdio_client

from mcp import ClientSession, StdioServerParameters

SERVER = Path(sys.executable).with_name("web-router-mcp")
CAPABILITIES = "web-router://capabilities"
TIMEOUT_S = 120


async def session_report() -> dict[str, Any]:
    params = StdioServerParameters(command=str(SERVER), env=dict(os.environ), cwd=os.getcwd())
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        initialized = await session.initialize()
        tools = await session.list_tools()
        status = await session.call_tool("budget_status", {})
        resource = await session.read_resource(CAPABILITIES)
        capabilities = json.loads("".join(getattr(block, "text", "") for block in resource.contents))
    return {
        "server": initialized.server_info.name,
        "tools": sorted(tool.name for tool in tools.tools),
        "budget_status_error": bool(status.is_error),
        "keyless": {method: capabilities.get("keyless", {}).get(method, []) for method in ("search", "extract")},
    }


def main() -> None:
    emit({"environment": environment(), "mcp": asyncio.run(asyncio.wait_for(session_report(), TIMEOUT_S))})


if __name__ == "__main__":
    main()
