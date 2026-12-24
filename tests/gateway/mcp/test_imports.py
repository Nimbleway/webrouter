"""Each MCP module imports on its own, in a fresh interpreter, with nothing of REST loaded first."""

from __future__ import annotations

import subprocess
import sys

import pytest


@pytest.mark.parametrize(
    "statement",
    [
        "import web_router_gateway.mcp",
        "from web_router_gateway.mcp.handles import KeyHandles",
        "import web_router_gateway.mcp.tools",
    ],
)
def test_an_mcp_module_imports_first(statement: str) -> None:
    done = subprocess.run([sys.executable, "-c", statement], capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
