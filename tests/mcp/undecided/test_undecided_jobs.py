"""A job with a result that has no policy decision yet: ``fetch_raw`` checks each one before it shows the report."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from tests.conftest import FakeBrowseProvider, FakeResearchProvider
from tests.mcp.undecided.conftest import BODY, Judge
from web_router.mcp.server import call_tool
from web_router.mcp.shaping import ToolOutput
from web_router.mcp.tools import WebRouterTools
from web_router.providers.base import Job
from web_router.routing.plan_type import Plan


async def started(tools: WebRouterTools, tool: str, planned: bool) -> None:
    """``tool`` called, itself or as the plan of a ``web_run``."""
    params: dict[str, Any] = {"task": "q"} if tool == "browse" else {"query": "q"}
    if not planned:
        await call_tool(tools, tool, params)
        return

    async def plan(prompt: str, **options: Any) -> Plan:
        return Plan(prompt=prompt, tool=tool, params=params)  # type: ignore[arg-type]

    async def submitted(plan: Plan, *_: Any) -> tuple[Any, None, float]:
        submit = tools.router.submit_browse if tool == "browse" else tools.router.submit_research
        return await submit(**params), None, 0.0

    tools.router.plan, tools.router.submit_planned = plan, submitted  # type: ignore[method-assign, assignment]
    await call_tool(tools, "web_run", {"prompt": "q"})


@pytest.mark.usefixtures("fake_browse_provider")
@pytest.mark.parametrize("tool", ["browse", "research"])
@pytest.mark.parametrize(("polls", "planned"), [(0, False), (2, False), (2, True)], ids=["at-once", "later", "planned"])
async def test_a_waiting_check_stays_tied_to_the_call_that_produced_the_result(
    judge: Judge, tools: WebRouterTools, monkeypatch: pytest.MonkeyPatch, tool: str, polls: int, planned: bool
) -> None:
    for provider in (FakeBrowseProvider, FakeResearchProvider):
        monkeypatch.setattr(provider, "polls_before_done", polls)
    monkeypatch.setattr(Job, "poll_interval", 0.01)
    tools.browse_wait = tools.research_wait = 0.0
    await started(tools, tool, planned)
    judge.down, judge.method = False, tool
    tools.browse_wait = tools.research_wait = 20.0
    polled = await call_tool(tools, f"{tool}_status", {"handle": f"{tool}-0001"})
    fetched = await call_tool(tools, "fetch_raw", {"handle": f"{tool}-0001"})
    assert "the answer" in str(polled) or BODY in str(polled)
    assert fetched.is_error and tools.store.get(f"{tool}-0001") is None
    assert judge.checked[:2] == [tool, f"{tool}_status"] and judge.checked[-1] == tool


def job(monkeypatch: pytest.MonkeyPatch, tools: WebRouterTools, *statuses: str) -> str:
    """A research job whose polls find ``statuses`` in turn, the report stored once one is not ``running``."""
    record, found, call = tools.store.add("research", job="a job"), iter(statuses), tools.call  # type: ignore[arg-type]

    async def poll(name: str, arguments: Any) -> Any:
        if name != "research_status":
            return await call(name, arguments)
        if (status := next(found)) != "running":
            record.raw = {"report": BODY}
        return ToolOutput({"handle": record.handle, "status": status})

    monkeypatch.setattr(tools, "call", poll)
    return record.handle


async def test_polls_with_no_decision_leave_one_check_of_the_report(
    judge: Judge, tools: WebRouterTools, monkeypatch: pytest.MonkeyPatch
) -> None:
    handle = job(monkeypatch, tools, "running", "completed", "completed")
    for _ in range(3):
        await call_tool(tools, "research_status", {"handle": handle})
    judge.down, judge.checked = False, []
    assert BODY in str(await call_tool(tools, "fetch_raw", {"handle": handle}))
    assert judge.checked == ["fetch_raw", "research_status"]


@pytest.mark.parametrize("word", ["partial", "completed"])
async def test_each_result_of_a_job_with_no_decision_is_checked(
    judge: Judge, tools: WebRouterTools, monkeypatch: pytest.MonkeyPatch, word: str
) -> None:
    handle = job(monkeypatch, tools, "partial", "completed")
    for _ in range(2):
        await call_tool(tools, "research_status", {"handle": handle})
    judge.down, judge.word = False, word
    fetched = await call_tool(tools, "fetch_raw", {"handle": handle})
    assert fetched.is_error and BODY not in str(fetched)


async def test_a_poll_that_passes_leaves_the_check_of_another_result(
    judge: Judge, tools: WebRouterTools, monkeypatch: pytest.MonkeyPatch
) -> None:
    handle = job(monkeypatch, tools, "partial", "completed", "partial")
    for judge.down in (True, True, False):
        await call_tool(tools, "research_status", {"handle": handle})
    judge.word = "completed"
    fetched = await call_tool(tools, "fetch_raw", {"handle": handle})
    assert fetched.is_error and BODY not in str(fetched)


@pytest.mark.parametrize(
    ("holds", "down"), [(BODY, True), (BODY, False), ("partial", True)], ids=["undecided", "refused", "during-another"]
)
async def test_fetch_raw_checks_the_result_of_a_poll_that_ends_beside_it(
    judge: Judge, tools: WebRouterTools, monkeypatch: pytest.MonkeyPatch, holds: str, down: bool
) -> None:
    handle = job(monkeypatch, tools, "partial", "completed")
    await call_tool(tools, "research_status", {"handle": handle})
    judge.down, judge.word = False, "completed"
    fetching, go = await judge.holding(holds, call_tool(tools, "fetch_raw", {"handle": handle}))
    judge.down = down
    assert (await call_tool(tools, "research_status", {"handle": handle})).is_error
    judge.down, judge.word = False, "completed" if down else ""  # a refusal holds, whatever a hook says next
    go.set()
    fetched = await fetching
    assert fetched.is_error and BODY not in str(fetched)


async def test_fetch_raw_checks_the_result_of_a_poll_still_in_its_check(
    judge: Judge, tools: WebRouterTools, monkeypatch: pytest.MonkeyPatch
) -> None:
    handle = job(monkeypatch, tools, "partial", "completed")
    judge.down, judge.word = False, "completed"
    await call_tool(tools, "research_status", {"handle": handle})
    fetching, fetch = await judge.holding(BODY, call_tool(tools, "fetch_raw", {"handle": handle}))
    polling, poll = await judge.holding("completed", call_tool(tools, "research_status", {"handle": handle}))
    fetch.set()
    fetched = await fetching
    poll.set()
    assert (await polling).is_error and fetched.is_error and BODY not in str(fetched)


@pytest.mark.parametrize("edits", [False, True], ids=["passes", "edits"])
async def test_fetch_raw_ending_during_a_poll_s_check_shows_only_what_the_hooks_changed(
    judge: Judge, tools: WebRouterTools, monkeypatch: pytest.MonkeyPatch, edits: bool
) -> None:
    handle = job(monkeypatch, tools, "partial", "completed")
    judge.down = False
    await call_tool(tools, "research_status", {"handle": handle})
    fetching, fetch = await judge.holding(BODY, call_tool(tools, "fetch_raw", {"handle": handle}))
    polling, poll = await judge.holding("completed", call_tool(tools, "research_status", {"handle": handle}))
    judge.edits = "fetch_raw" if edits else ""
    fetch.set()
    fetched = await fetching
    poll.set()
    assert not (await polling).is_error
    if edits:
        assert "edited" in str(fetched) and BODY not in str(fetched) and tools.store.get(handle) is None
        return
    assert fetched.is_error and "try again shortly" in str(fetched) and BODY not in str(fetched)
    assert BODY in str(await call_tool(tools, "fetch_raw", {"handle": handle}))  # the refusal lost nothing


@pytest.mark.parametrize("undecided", ["first", "second", "cancelled"])
async def test_a_check_with_no_decision_waits_when_an_equal_one_passes(
    judge: Judge, tools: WebRouterTools, monkeypatch: pytest.MonkeyPatch, undecided: str
) -> None:
    handle = job(monkeypatch, tools, "completed", "completed")
    first, go = await judge.holding("completed", call_tool(tools, "research_status", {"handle": handle}))
    judge.down = undecided == "second"
    second = await call_tool(tools, "research_status", {"handle": handle})
    judge.down = undecided == "first"
    if undecided == "cancelled":
        first.cancel()
    go.set()
    await asyncio.wait([first])
    assert second.is_error == (undecided == "second")
    judge.down, judge.word = False, "completed"
    assert (await call_tool(tools, "fetch_raw", {"handle": handle})).is_error


@pytest.mark.parametrize("down", [False, True])
async def test_a_poll_beside_the_check_of_an_equal_result(
    judge: Judge, tools: WebRouterTools, monkeypatch: pytest.MonkeyPatch, down: bool
) -> None:
    handle = job(monkeypatch, tools, "completed", "completed")
    await call_tool(tools, "research_status", {"handle": handle})
    judge.down = False
    fetching, go = await judge.holding("completed", call_tool(tools, "fetch_raw", {"handle": handle}))
    judge.down = down
    assert (await call_tool(tools, "research_status", {"handle": handle})).is_error == down
    judge.down, judge.checked = False, []
    go.set()
    assert BODY in str(await fetching)
    assert judge.checked == ["research_status"] * down  # the poll's own check, when it got no decision
