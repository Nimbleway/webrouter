"""Page evaluation over local Chromium's CDP connection in browser tests."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

import httpx

from web_router.providers._local_cdp import CdpConnection


def http_base(cdp_url: str) -> str:
    return f"http://{urlsplit(cdp_url).netloc}"


def evaluate(cdp_url: str, expression: str) -> Any:
    """Run an expression in the first page of the local browser."""
    targets = httpx.get(f"{http_base(cdp_url)}/json/list", timeout=10).json()
    page = urlsplit(next(target for target in targets if target["type"] == "page")["webSocketDebuggerUrl"])
    assert page.port is not None
    with CdpConnection(page.port, page.path) as cdp:
        result = cdp.call("Runtime.evaluate", {"expression": expression, "returnByValue": True, "awaitPromise": True})
    return result["result"]["value"]
