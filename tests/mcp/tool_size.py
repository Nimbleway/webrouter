"""The tool list as a client is sent it, and its size."""

from __future__ import annotations

import json
from typing import Any

from web_router.mcp.tools import WebRouterTools


def size_of(value: Any) -> int:
    return len(json.dumps(value, separators=(",", ":")))


def listed_by(tools: WebRouterTools) -> list[dict[str, Any]]:
    """The tool list as a client is sent it."""
    return [tool.model_dump(mode="json", by_alias=True, exclude_none=True) for tool in tools.list_tools()]
