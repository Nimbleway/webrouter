"""What a job's policy check sees and spends from: the answer's decision, the caller's budget. Offline: the fakes."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest

from tests.cache._routers import of
from tests.test_hooks_jobs import PROMPT, browser_use  # noqa: F401 -- the fixture stands in for the backend
from tests.test_hooks_jobs_polls import Answers
from web_router import AsyncWebRouter, Budget, BudgetExceededError, WebRouter
from web_router.exceptions import DeadlineExceededError, ProviderError, ResearchTimeoutError
from web_router.providers._deadline import current_deadline
from web_router.routing import PriceSnapshot, price_snapshot

pytestmark = pytest.mark.filterwarnings("ignore:WebRouter:RuntimeWarning")  # the sync router, run by async tests

PRICES = PriceSnapshot(version="v2", overrides={("search", "fake", None): 0.25, ("research", "fake", None): 0.5})


@asynccontextmanager
async def budgeted(router: Any, budget: Budget) -> AsyncIterator[Any]:
    """``router.budget``, entered as either router's is."""
    if isinstance(router, WebRouter):
        with router.budget(budget) as shared:
            yield shared
    else:
        async with router.budget(budget) as shared:
            yield shared


class Undecided:
    """Notes the decision each answer came with, and removes it."""

    fail_open = False

    def __init__(self) -> None:
        self.saw: list[Any] = []

    async def before_call(self, call: Any) -> None: ...

    async def after_call(self, call: Any, response: dict[str, Any]) -> dict[str, Any]:
        self.saw.append(response["decision"])
        return {**response, "decision": None}


class Searches(Undecided):
    """Makes a call of its own on ``router`` for each answer it checks."""

    router: Any

    async def after_call(self, call: Any, response: dict[str, Any]) -> None:
        if call.method == "research":
            self.saw.append(current_deadline())
            await of(self.router.search("is this allowed?"))


@pytest.mark.parametrize("cls", [WebRouter, AsyncWebRouter])
@pytest.mark.parametrize("polls", [0, 1], ids=["answered-at-start", "answered-later"])
async def test_a_decision_a_hook_removes_stays_removed(
    cls: Any, polls: int, fake_research_provider: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fake_research_provider, "polls_before_done", polls)
    hook = Undecided()
    router = cls("fake", hooks=[hook])
    async with budgeted(router, Budget(time_limit_s=600)):
        job = await of(router.submit_research("q"))
    for _ in range(2):
        assert (await job.aresult()).decision is None and job.progress.response.decision is None
    assert [saw["decision_id"] for saw in hook.saw] == [job.decision.decision_id]


@pytest.mark.usefixtures("fake_provider", "fake_research_provider")
@pytest.mark.parametrize("submit", [True, False], ids=["job", "call"])
@pytest.mark.parametrize("cls", [WebRouter, AsyncWebRouter])
async def test_a_paid_call_a_hook_makes_spends_from_the_budget_of_the_poll_that_started_the_check(
    cls: Any, submit: bool
) -> None:
    hook = Searches()
    router = hook.router = cls("fake", hooks=[hook])
    with price_snapshot(PRICES):
        async with budgeted(router, Budget(max_cost_usd=1.0)) as shared:
            if submit:
                await (await of(router.submit_research("q"))).aresult(timeout=30)
                assert hook.saw == [None], "one poll's timeout does not cut short the check every poll waits for"
            else:
                await of(router.research("q"))
    assert (shared.status().spent_usd, shared.status().reserved_usd) == (0.75, 0.0)


@pytest.mark.usefixtures("fake_research_provider")
@pytest.mark.parametrize("cls", [WebRouter, AsyncWebRouter])
async def test_a_paid_call_a_hook_makes_past_the_shared_budget_is_refused_before_it_is_sent(
    cls: Any, fake_provider: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[Any] = []
    monkeypatch.setattr(fake_provider, "_respond", lambda self, request: sent.append(request))
    hook = Searches()
    router = hook.router = cls("fake", hooks=[hook])
    with price_snapshot(PRICES):
        async with budgeted(router, Budget(max_cost_usd=0.6)) as shared:
            job = await of(router.submit_research("q"))
            with pytest.raises(BudgetExceededError):
                await of(job.result() if cls is WebRouter else job.aresult())
    assert (sent, shared.status().spent_usd, job.progress.response) == ([], 0.5, None)


@pytest.mark.usefixtures("browser_use")
async def test_a_planned_jobs_hook_may_remove_the_decision_it_sees() -> None:
    hook = Undecided()
    router = AsyncWebRouter(hooks=[hook])
    plan = await router.plan(PROMPT, tool="browse")
    job, answer, _ = await router.submit_planned(plan, None, 5.0)
    assert answer is not None and answer.decision is None and (await job.aresult()).decision is None
    assert [saw["decision_id"] for saw in hook.saw] == [plan.decision.decision_id]


@pytest.mark.usefixtures("fake_research_provider")
@pytest.mark.parametrize(
    "error",
    [DeadlineExceededError("search", 1.0), ProviderError("search", "slow", original=httpx.ReadTimeout("slow"))],
    ids=["deadline", "request"],
)
@pytest.mark.parametrize("cls", [WebRouter, AsyncWebRouter])
async def test_a_hooks_own_time_limit_is_not_reported_as_the_runs(cls: Any, error: Exception) -> None:
    job = await of(cls("fake", hooks=[Answers(error, "filtered")]).submit_research("q"))
    result = job.result if cls is WebRouter else job.aresult
    with pytest.raises(type(error)):
        await of(result(timeout=0))
    assert (await of(result(timeout=0))).answer == "filtered"


@pytest.mark.parametrize("cls", [WebRouter, AsyncWebRouter])
async def test_a_poll_cut_off_while_the_run_goes_on_is_the_runs_timeout_with_hooks_too(
    cls: Any, fake_research_provider: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    def late(*_: Any) -> Any:
        raise DeadlineExceededError("fake", 1.0)

    monkeypatch.setattr(fake_research_provider, "polls_before_done", 1)
    job = await of(cls("fake", hooks=[Answers("filtered")]).submit_research("q"))
    monkeypatch.setattr(fake_research_provider, "poll", late)
    monkeypatch.setattr(fake_research_provider, "apoll", late)
    with pytest.raises(ResearchTimeoutError):
        await of(job.result() if cls is WebRouter else job.aresult())


@pytest.mark.parametrize("cls", [WebRouter, AsyncWebRouter])
async def test_a_poll_cut_off_while_another_waits_for_the_hook_is_the_runs_timeout(
    cls: Any, fake_research_provider: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fake_research_provider, "polls_before_done", 1)
    hook = Answers("filtered")
    hook.go.clear()
    job = await of(cls("fake", hooks=[hook]).submit_research("q"))
    others: list[asyncio.Task[Any]] = []

    async def cut_off(*_: Any) -> Any:
        monkeypatch.undo()
        others.append(asyncio.create_task(job.astatus()))
        while not hook.checks:
            await asyncio.sleep(0)
        raise DeadlineExceededError("fake", 1.0)

    loop = asyncio.get_running_loop()
    monkeypatch.setattr(fake_research_provider, "apoll", cut_off)
    monkeypatch.setattr(
        fake_research_provider, "poll", lambda *_: asyncio.run_coroutine_threadsafe(cut_off(), loop).result(5)
    )
    with pytest.raises(ResearchTimeoutError):
        await (asyncio.to_thread(job.result) if cls is WebRouter else job.aresult())
    hook.go.set()
    assert (await others[0]).response.answer == "filtered"
