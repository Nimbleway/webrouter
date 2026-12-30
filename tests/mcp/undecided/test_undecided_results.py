"""A result that has no policy decision yet: ``fetch_raw`` checks it before it shows it, and once is enough."""

from __future__ import annotations

from typing import Any

import pytest

from tests.mcp.undecided.conftest import BODY, PAGE, URL, Judge
from web_router.mcp.server import call_tool
from web_router.mcp.tools import WebRouterTools
from web_router.routing.plan_type import Plan
from web_router.types import ExtractResponse

BOTH = pytest.mark.parametrize(
    ("raw", "asked"), [([{"md": BODY}], {}), (None, {"text": True})], ids=["payload", "text"]
)
"""What ``fetch_raw`` shows of a result: its payload, or a read page's text."""


async def extracted(tools: WebRouterTools) -> str:
    await call_tool(tools, "extract", {"urls": [URL]})
    return "extract-0001"


@BOTH
async def test_fetch_raw_checks_a_result_with_no_decision_before_it_shows_it(
    judge: Judge, tools: WebRouterTools, asked: dict[str, Any]
) -> None:
    handle = await extracted(tools)
    judge.down, judge.word = False, URL
    fetched = await call_tool(tools, "fetch_raw", {"handle": handle, **asked})
    assert fetched.is_error and BODY not in str(fetched)
    assert judge.checked == ["extract", "fetch_raw", "extract"] and tools.store.get(handle) is None


async def test_fetch_raw_refuses_a_result_its_check_changes(judge: Judge, tools: WebRouterTools) -> None:
    handle = await extracted(tools)
    judge.down, judge.filters = False, True
    fetched = await call_tool(tools, "fetch_raw", {"handle": handle})
    assert fetched.is_error and "part of this result was removed" in str(fetched)
    assert tools.store.get(handle) is None


async def test_a_changed_result_is_dropped_when_a_waiting_check_gets_no_answer(
    judge: Judge, tools: WebRouterTools
) -> None:
    handle = await extracted(tools)
    judge.down, judge.filters = "extract", True
    assert (await call_tool(tools, "fetch_raw", {"handle": handle})).is_error
    assert tools.store.get(handle) is None


async def test_a_result_is_checked_until_it_has_its_decision_and_not_after(judge: Judge, tools: WebRouterTools) -> None:
    handle = await extracted(tools)
    judge.down = "extract"
    for _ in range(2):
        assert (await call_tool(tools, "fetch_raw", {"handle": handle})).is_error
    judge.down, judge.checked = False, []
    for _ in range(2):
        assert BODY in str(await call_tool(tools, "fetch_raw", {"handle": handle}))
    assert judge.checked == ["fetch_raw", "extract", "fetch_raw"]


async def test_a_waiting_check_masks_the_credentials_set_when_it_runs(
    judge: Judge, tools: WebRouterTools, monkeypatch: pytest.MonkeyPatch
) -> None:
    handle = await extracted(tools)
    judge.down, judge.word = False, BODY
    monkeypatch.setenv("EXA_API_KEY", BODY)
    assert not (await call_tool(tools, "fetch_raw", {"handle": handle})).is_error


async def test_a_result_with_its_decision_is_not_checked_again(judge: Judge, tools: WebRouterTools) -> None:
    judge.down = False
    assert BODY in str(await call_tool(tools, "fetch_raw", {"handle": await extracted(tools)}))
    assert judge.checked == ["extract", "fetch_raw"]


async def test_a_refused_fetch_raw_does_not_hold_back_the_one_beside_it(judge: Judge, tools: WebRouterTools) -> None:
    judge.down = False
    handle = await extracted(tools)
    fetching, fetch = await judge.holding(BODY, call_tool(tools, "fetch_raw", {"handle": handle}))
    refusing, refusal = await judge.holding("try again", call_tool(tools, "fetch_raw", {"handle": handle}))
    fetch.set()  # the first ends while the second's error is still being checked
    fetched = await fetching
    refusal.set()
    assert (await refusing).is_error and BODY in str(fetched)


async def test_fetch_raw_waits_for_the_check_of_a_poll_s_error(
    judge: Judge, tools: WebRouterTools, monkeypatch: pytest.MonkeyPatch
) -> None:
    judge.down, call = False, tools.call
    handle = await extracted(tools)

    async def failing(name: str, arguments: Any) -> Any:
        if name == "research_status":
            raise ValueError("the poll failed")
        return await call(name, arguments)

    monkeypatch.setattr(tools, "call", failing)
    poll = call_tool(tools, "research_status", {"handle": handle})
    polling, polled = await judge.holding("the poll failed", poll)
    assert "try again shortly" in str(await call_tool(tools, "fetch_raw", {"handle": handle}))
    polled.set()
    await polling
    assert BODY in str(await call_tool(tools, "fetch_raw", {"handle": handle}))


@BOTH
async def test_the_result_of_a_plan_is_checked_as_the_call_it_ran(
    judge: Judge, tools: WebRouterTools, monkeypatch: pytest.MonkeyPatch, raw: Any, asked: dict[str, Any]
) -> None:
    async def planned(prompt: str, **options: Any) -> Plan:
        return Plan(prompt=prompt, tool="extract", params={"urls": [URL]})

    async def ran(plan: Plan, **options: Any) -> ExtractResponse:
        return ExtractResponse(provider="fake", documents=[PAGE], raw=raw)

    monkeypatch.setattr(tools.router, "plan", planned)
    monkeypatch.setattr(tools.router, "run", ran)
    for _ in range(2):  # the second gets its decision at once
        await call_tool(tools, "web_run", {"prompt": "read it"})
        judge.down = False
    for handle in ("web_run-0001", "web_run-0002"):
        assert BODY in str(await call_tool(tools, "fetch_raw", {"handle": handle, **asked}))
    assert judge.checked == ["extract", "extract", "fetch_raw", "extract", "fetch_raw"]
