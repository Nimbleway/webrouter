"""The MCP package imports on its own, in a fresh interpreter, with nothing of REST loaded first."""

from __future__ import annotations

import subprocess
import sys


def test_an_mcp_module_imports_first() -> None:
    done = subprocess.run(
        [sys.executable, "-c", "import web_router_gateway.mcp"], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr
