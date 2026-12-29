"""Policy hooks on submitted, planned and reattached jobs. Offline: the fake backends."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest

from tests.cache._routers import of
from tests.hook_helpers import Refuser
from tests.spend_helpers import Kept
from tests.test_hooks_jobs_polls import Answers
from tests.test_reattach import RUNS, backends  # noqa: F401 -- the fixture registers the fake account's backends
from web_router import AsyncWebRouter, Budget, PolicyError, PolicyUnavailableError, WebRouter
from web_router.registry import get_browse_provider_class
from web_router.routing import PriceSnapshot, price_snapshot
from web_router.types import BrowseResponse, ResearchProgress, ResearchResponse
from web_router.types_browse import BrowseProgress

pytestmark = pytest.mark.filterwarnings("ignore:WebRouter:RuntimeWarning")  # the sync router, run by async tests
ROUTERS = pytest.mark.parametrize("cls", [WebRouter, AsyncWebRouter])
RUN = {"research": "run-1", "browse": "task-1"}


@dataclass
class Filters(Refuser):
    """Rewrites every answer."""

    async def after_call(self, call: Any, response: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(call)
        return {**response, "answer": "filtered"}


@ROUTERS
@pytest.mark.parametrize("tool", RUN)
@pytest.mark.parametrize("polls", [0, 1], ids=["answered-at-start", "answered-later"])
async def test_a_submitted_job_shows_only_the_answer_the_hooks_leave(
    cls: Any, tool: str, polls: int, monkeypatch: pytest.MonkeyPatch, request: Any
) -> None:
    provider = request.getfixturevalue(f"fake_{tool}_provider")
    monkeypatch.setattr(provider, "polls_before_done", polls)
    hook = Filters()
    job = await of(getattr(cls("fake", hooks=[hook]), f"submit_{tool}")("q"))
    assert job.progress.response is None, "no answer shows before the hooks saw it"
    for _ in range(2):
        response = (await job.astatus()).response
        assert (response.answer, response.raw) == ("filtered", None)
    asked = [call.id for call in hook.calls]
    assert len(set(asked)) == 1 and hook.calls[-1].method == tool
    assert "provider" not in hook.calls[-1].data and hook.calls[0].data["provider"] == "fake"
    assert asked.count(asked[0]) == 2, "the start once, the answer once"


@ROUTERS
@pytest.mark.parametrize("tool", RUN)
async def test_a_refused_submit_starts_no_run(cls: Any, tool: str, request: Any, monkeypatch: Any) -> None:
    provider = request.getfixturevalue(f"fake_{tool}_provider")
    started: list[Any] = []
    monkeypatch.setattr(provider, "submit", lambda self, sent: started.append(sent))
    monkeypatch.setattr(provider, "asubmit", lambda self, sent: started.append(sent))
    with pytest.raises(PolicyError):
        await of(getattr(cls("fake", hooks=[Refuser()]), f"submit_{tool}")("a secret"))
    assert started == []


@ROUTERS
@pytest.mark.parametrize("tool", RUN)
@pytest.mark.parametrize("state", ["running", "completed"])
async def test_a_reattached_run_shows_only_the_answer_the_hooks_leave(cls: Any, tool: str, state: str) -> None:
    RUNS[("acct-a", RUN[tool])] = {"polls": 0, "state": state}  # a running one completes on its second poll
    hook = Filters()
    router = cls("fake-account", hooks=[hook])
    job = await of(getattr(router, f"reattach_{tool}")(RUN[tool], "q", provider="fake-account"))
    assert job.progress.response is None
    for _ in range(2):
        assert (await job.astatus()).response.answer == "filtered"
    before, after = hook.calls
    assert before.id == after.id and before.method == tool and before.data["provider"] == "fake-account"


@ROUTERS
@pytest.mark.parametrize("tool", RUN)
async def test_a_refused_reattach_asks_the_backend_nothing(cls: Any, tool: str) -> None:
    RUNS[("acct-a", RUN[tool])] = {"polls": 0, "state": "running"}
    router = cls("fake-account", hooks=[Refuser()])
    with pytest.raises(PolicyError):
        await of(getattr(router, f"reattach_{tool}")(RUN[tool], "a secret", provider="fake-account"))
    assert RUNS[("acct-a", RUN[tool])]["polls"] == 0


def test_a_refused_answer_is_logged_once(fake_research_provider: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fake_research_provider, "polls_before_done", 1)
    router, kept = WebRouter("fake", hooks=[Refuser(word="fake")]), Kept()
    router._hooks[0].word = "answer"  # the start passes; every research answer has this field
    router.log_spend(kept)
    job = router.submit_research("q")
    for _ in range(2):
        with pytest.raises(PolicyError):
            job.result()
    assert len(kept.entries) == 1


BILLED = 0.1
PRICES = PriceSnapshot(version="v2", overrides={("browse", "browser-use", None): 0.6})
PROMPT = "Open https://example.com and find the pricing page"


@pytest.fixture
def browser_use(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The runs Browser Use was asked to start; each answers on its first poll and bills ``BILLED``."""
    monkeypatch.setenv("BROWSER_USE_API_KEY", "test-key")
    provider, log = get_browse_provider_class("browser-use"), []
    answer = BrowseResponse(provider="browser-use", task="t", answer="found", cost_usd=BILLED, cost_source="reported")

    async def begin(self: Any, request: Any) -> BrowseProgress:
        log.append(request.task)
        return BrowseProgress(job_id="j", state="running")

    async def fetch(self: Any, request: Any, job_id: str) -> BrowseProgress:
        return BrowseProgress(job_id=job_id, state="completed", response=answer)

    monkeypatch.setattr(provider, "_abegin", begin)
    monkeypatch.setattr(provider, "_afetch", fetch)
    return log


@pytest.mark.parametrize(
    ("word", "runs", "spent"), [("found", 1, BILLED), ("pricing", 0, 0.0)], ids=["answer-refused", "start-refused"]
)
async def test_a_refused_planned_job_spends_what_it_billed(
    browser_use: list[str], word: str, runs: int, spent: float
) -> None:
    router, kept = AsyncWebRouter(hooks=[Refuser(word="not in the plan")]), Kept()
    router.log_spend(kept)
    with price_snapshot(PRICES):
        async with router.budget(Budget(max_cost_usd=1.0)) as shared:
            plan = await router.plan(PROMPT, tool="browse")
            router._hooks[0].word = word
            with pytest.raises(PolicyError):
                await router.submit_planned(plan, None, 5.0)
    assert len(browser_use) == len(kept.entries) == runs
    assert (shared.status().spent_usd, shared.status().reserved_usd) == (spent, 0.0)


@pytest.mark.usefixtures("browser_use")
async def test_a_planned_jobs_checked_answer_times_the_whole_run() -> None:
    router = AsyncWebRouter(hooks=[Filters()])
    with price_snapshot(PRICES):
        plan = await router.plan(PROMPT, tool="browse")
        job, answer, _ = await router.submit_planned(plan, Budget(max_cost_usd=1.0), 5.0)
    assert answer.answer == job.progress.response.answer == "filtered"
    (whole,), (start,) = answer.decision.attempts, job.decision.attempts
    assert whole.seconds > start.seconds, "as run()'s does, not the time to its start"


async def test_a_planned_job_whose_check_decides_nothing_is_returned_without_its_answer(browser_use: list[str]) -> None:
    router = AsyncWebRouter(hooks=[Answers(PolicyUnavailableError("down"), "filtered")])
    job, answer, _ = await router.submit_planned(await router.plan(PROMPT, tool="browse"), None, 5.0)
    assert (answer, job.state) == (None, "completed") and (await job.aresult()).answer == "filtered"
    assert len(browser_use) == 1, "the billed run is not lost"


@pytest.mark.usefixtures("browser_use")
async def test_a_planned_job_still_running_is_checked_by_the_poll_that_sees_its_answer() -> None:
    router = AsyncWebRouter(hooks=[Filters()])
    job, answer, _ = await router.submit_planned(await router.plan(PROMPT, tool="browse"), None, 0.0)
    if answer is None:  # a spent wait may still see an answer already there
        answer = await job.aresult()
    assert answer.answer == job.progress.response.answer == "filtered"


def test_a_running_jobs_note_is_not_shown_and_a_failed_runs_reason_is(
    fake_research_provider: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    states = iter(["running", "failed", "completed", "completed"])
    monkeypatch.setattr(fake_research_provider, "polls_before_done", 1)
    router, answer = WebRouter("fake", hooks=[Filters()]), ResearchResponse(provider="fake", query="q", answer="a")

    def poll(self: Any, sent: Any, job_id: str) -> ResearchProgress:
        state = next(states)
        return ResearchProgress(
            job_id=job_id, state=state, detail="why", response=answer if state == "completed" else None
        )

    monkeypatch.setattr(fake_research_provider, "poll", poll)
    job, refused = router.submit_research("q"), WebRouter("fake", hooks=[Refuser(word="answer")]).submit_research("q")
    assert (job.status().detail, job.status().detail) == (None, "why")
    assert router.submit_research("q").status().detail is None, "an answer that passed says nothing of the note"
    with pytest.raises(PolicyError):
        refused.status()
    assert refused.progress.detail is None
