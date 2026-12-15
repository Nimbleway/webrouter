"""Shared setup for the MCP status wait tests."""

from __future__ import annotations

import json
from typing import Any

import pytest

from web_router.constants import MCP_TOOL_RESEARCH
from web_router.mcp.server import call_tool
from web_router.mcp.tools import WebRouterTools
from web_router.providers.base import Job


@pytest.fixture(autouse=True)
def quick_polls(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Job, "poll_interval", 0.01)
    monkeypatch.setattr(Job, "poll_max_interval", 0.01)


def status_payload(result: Any) -> dict[str, Any]:
    assert not result.is_error, result.content[0].text
    return dict(json.loads(result.content[0].text))


async def start_research(tools: WebRouterTools, wait: float) -> str:
    """A research run left going by ``research`` (the fixture's zero wait), then the status tool's wait set."""
    pending = status_payload(await call_tool(tools, MCP_TOOL_RESEARCH, {"query": "why"}))
    assert pending["state"] == "running"
    tools.research_wait = wait
    return str(pending["handle"])
