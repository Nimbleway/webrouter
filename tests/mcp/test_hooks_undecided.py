"""Results of one job that have no policy decision yet, while other polls of it are checked."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from tests.hook_helpers import Refuser
from tests.mcp.conftest import FAKE
from web_router import PolicyError
from web_router.client import AsyncWebRouter
from web_router.exceptions_policy import PolicyUnavailableError
from web_router.mcp.hooks import ToolChecks
from web_router.mcp.server import call_tool
from web_router.mcp.tools import WebRouterTools


class RefusesTheReport:
    """Allows a running job once told to; gives the finished one no decision at first, then refuses it."""

    fail_open = False

    def __init__(self) -> None:
        self.told, self.asked = asyncio.Event(), False

    async def before_call(self, call: Any) -> None:
        return None

    async def after_call(self, call: Any, response: dict[str, Any]) -> None:
        if response.get("status") == "running":
            await self.told.wait()
        elif response.get("status") == "completed":
            first, self.asked = not self.asked, True
            raise PolicyUnavailableError("no answer") if first else PolicyError("refused")


@pytest.mark.parametrize("order", [("running", "completed"), ("completed", "running")])
async def test_a_poll_that_passes_leaves_another_polls_result_to_be_checked(
    fake_provider: Any, monkeypatch: pytest.MonkeyPatch, order: tuple[str, str]
) -> None:
    hook = RefusesTheReport()
    monkeypatch.setattr("web_router.mcp.hooks.configured_hooks", lambda: (hook,))
    async with AsyncWebRouter(FAKE) as router:
        tools = WebRouterTools(router)
        handle = tools.store.add("research", raw={"answer": "the report"}).handle

        async def poll(status: str) -> None:
            checks = ToolChecks(tools, "research_status", {"handle": handle})
            await checks.before()
            await checks.after(json.dumps({"handle": handle, "status": status}), None, handle)

        polls = []
        for status in order:
            polls.append(asyncio.create_task(poll(status)))
            await asyncio.sleep(0)  # its check has started before the next poll's
        hook.told.set()
        ended = await asyncio.gather(*polls, return_exceptions=True)
        result = await call_tool(tools, "fetch_raw", {"handle": handle})
    assert sorted(type(end).__name__ for end in ended) == ["NoneType", "PolicyUnavailableError"]
    assert result.is_error and "the report" not in str(result)


async def test_a_result_that_passed_is_not_checked_again_for_fetch_raw(
    fake_provider: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    checked = []

    class Counts(Refuser):
        async def after_call(self, call: Any, response: dict[str, Any]) -> dict[str, Any] | None:
            checked.append(call.method)
            return None

    monkeypatch.setattr("web_router.mcp.hooks.configured_hooks", lambda: (Counts(),))
    async with AsyncWebRouter(FAKE) as router:
        tools = WebRouterTools(router)
        found = await call_tool(tools, "search", {"query": "q"})
        handle = found.structured_content["handle"]
        tools.store.get(handle).raw = {"from": "vendor"}  # type: ignore[union-attr]
        raw = await call_tool(tools, "fetch_raw", {"handle": handle})
    assert not raw.is_error, raw
    assert checked == ["search", "fetch_raw"]
