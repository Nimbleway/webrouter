"""A handle whose result the hooks are still checking: ``fetch_raw`` gets nothing from it until the check ends."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from tests.hook_helpers import Refuser
from tests.mcp.conftest import FAKE
from web_router.client import AsyncWebRouter
from web_router.exceptions import WebRouterError
from web_router.exceptions_policy import PolicyError
from web_router.mcp.server import call_tool
from web_router.mcp.shaping import ToolOutput
from web_router.mcp.tools import WebRouterTools


class Gate(Refuser):
    """Holds a poll's results check open until ``opened``, then refuses it; every other check passes."""

    def __init__(self) -> None:
        super().__init__()
        self.opened = asyncio.Event()
        self.waiting = asyncio.Event()
        self.refuse = True

    async def after_call(self, call: Any, response: dict[str, Any]) -> dict[str, Any] | None:
        if call.method == "research_status":
            self.waiting.set()
            await self.opened.wait()
            if self.refuse:
                raise PolicyError("the report quotes a secret")
        return None


@pytest.fixture
def gate(monkeypatch: pytest.MonkeyPatch, fake_provider: Any) -> Gate:
    hook = Gate()
    monkeypatch.setattr("web_router.mcp.hooks.configured_hooks", lambda: (hook,))
    return hook


async def _poll_beside_fetch(tools: WebRouterTools, gate: Gate, handle: str) -> tuple[Any, Any]:
    """A poll held in its check, and a ``fetch_raw`` of the same handle sent meanwhile."""
    poll = asyncio.create_task(call_tool(tools, "research_status", {"handle": handle}))
    await gate.waiting.wait()
    fetched = await call_tool(tools, "fetch_raw", {"handle": handle})
    gate.opened.set()
    return await poll, fetched


def _polled(monkeypatch: pytest.MonkeyPatch, tools: WebRouterTools, *, fails: bool = False) -> str:
    """A research job whose poll stores the finished report as its raw payload, as ``research_status`` does."""
    record = tools.store.add("research", job="a job")  # type: ignore[arg-type]
    call = tools.call

    async def poll(name: str, arguments: Any) -> ToolOutput:
        if name != "research_status":
            return await call(name, arguments)
        record.raw = {"report": "the secret report"}
        if fails:
            raise WebRouterError("the job failed")
        return ToolOutput({"handle": record.handle, "status": "done"})

    monkeypatch.setattr(tools, "call", poll)
    return record.handle


async def test_fetch_raw_during_a_poll_s_check_gets_no_payload(gate: Gate, monkeypatch: pytest.MonkeyPatch) -> None:
    async with AsyncWebRouter(FAKE) as router:
        tools = WebRouterTools(router)
        handle = _polled(monkeypatch, tools)
        polled, fetched = await _poll_beside_fetch(tools, gate, handle)
    assert polled.is_error and fetched.is_error and "secret report" not in str(fetched)
    assert tools.store.get(handle) is None


@pytest.mark.parametrize("fails", [False, True], ids=["allowed", "failed"])
async def test_a_handle_is_readable_again_once_its_check_ends(
    gate: Gate, monkeypatch: pytest.MonkeyPatch, fails: bool
) -> None:
    gate.refuse = False
    gate.opened.set()
    async with AsyncWebRouter(FAKE) as router:
        tools = WebRouterTools(router)
        handle = _polled(monkeypatch, tools, fails=fails)
        await call_tool(tools, "research_status", {"handle": handle})
        fetched = await call_tool(tools, "fetch_raw", {"handle": handle})
    assert not fetched.is_error and "secret report" in str(fetched)


async def test_a_cancelled_poll_leaves_its_handle_readable(gate: Gate, monkeypatch: pytest.MonkeyPatch) -> None:
    async with AsyncWebRouter(FAKE) as router:
        tools = WebRouterTools(router)
        handle = _polled(monkeypatch, tools)
        poll = asyncio.create_task(call_tool(tools, "research_status", {"handle": handle}))
        await gate.waiting.wait()
        poll.cancel()
        with pytest.raises(asyncio.CancelledError):
            await poll
        gate.refuse = False
        gate.opened.set()
        fetched = await call_tool(tools, "fetch_raw", {"handle": handle})
    assert not fetched.is_error and "secret report" in str(fetched)
