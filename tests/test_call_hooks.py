"""Call hooks on ``WebRouter`` and ``AsyncWebRouter``: what they see, how they refuse, how they filter.

Each tool's ``auto`` runs over the three fake members of ``tests.routing_helpers``,
``first`` and ``second`` failing before they send anything and ``third``
answering, so the members called show whether a hook stopped the call.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from tests.plan_helpers import PARAMS, PROMPT, URL, called_fixture, chooser  # noqa: F401  (fixture)
from tests.routing_helpers import MEMBERS, Tool
from tests.spend_helpers import Kept
from web_router import AsyncWebRouter, HookedCall, HookRefusedError, RouteDecision, RouteRequest, WebRouter
from web_router.exceptions import ConfigurationError, DeadlineExceededError

ARGS: dict[str, tuple[tuple[Any, ...], dict[str, Any]]] = {
    "search": (("who won",), {}),
    "extract": ((["https://a.test", "https://b.test"],), {}),
    "answer": (("who won",), {}),
    "research": (("who won",), {}),
    "browse": (("book a table",), {"start_url": "https://c.test"}),
}
SEEN: dict[str, tuple[str | None, tuple[str, ...]]] = {
    "search": ("who won", ()),
    "extract": (None, ("https://a.test", "https://b.test")),
    "answer": ("who won", ()),
    "research": ("who won", ()),
    "browse": ("book a table", ("https://c.test",)),
}


def _router(cls: type, hooks: list[object], **kwargs: Any) -> Any:
    return cls(provider_config={"auto": {"chain": list(MEMBERS)}}, hooks=hooks, **kwargs)


def _call(router: WebRouter, tool: Tool) -> Any:
    args, options = ARGS[tool.name]
    return getattr(router, tool.name)(*args, **options)


async def _acall(router: AsyncWebRouter, tool: Tool) -> Any:
    args, options = ARGS[tool.name]
    return await getattr(router, tool.name)(*args, **options)


class Recorder:
    def __init__(self) -> None:
        self.before: list[HookedCall] = []
        self.after: list[tuple[HookedCall, Any]] = []

    def before_call(self, call: HookedCall) -> None:
        self.before.append(call)

    def after_call(self, call: HookedCall, response: Any) -> None:
        self.after.append((call, response))


class Refuse:
    name = "site-policy"

    def before_call(self, call: HookedCall) -> None:
        raise HookRefusedError("blocked site")


def test_a_hook_sees_the_call_and_its_response(tool: Tool, called: list[str]) -> None:
    recorder = Recorder()
    response = _call(_router(WebRouter, [recorder]), tool)
    (call,) = recorder.before
    assert (call.tool, (call.query, call.urls)) == (tool.name, SEEN[tool.name])
    ((after_call, seen_response),) = recorder.after
    assert after_call is call
    assert seen_response.provider == response.provider == "third"


def test_a_refusal_stops_the_call_before_any_backend_runs(tool: Tool, called: list[str]) -> None:
    with pytest.raises(HookRefusedError, match="refused by site-policy: blocked site") as raised:
        _call(_router(WebRouter, [Refuse(), Recorder()]), tool)
    assert (raised.value.hook, raised.value.reason) == ("site-policy", "blocked site")
    assert called == []


@pytest.mark.parametrize("tool", ["search"], indirect=True)
def test_after_call_hands_on_the_response_it_returns(tool: Tool, called: list[str]) -> None:
    class Relabel:
        def after_call(self, call: HookedCall, response: Any) -> Any:
            return response.model_copy(update={"results": []})

    recorder = Recorder()
    response = _call(_router(WebRouter, [Relabel(), recorder]), tool)
    assert response.results == []
    assert recorder.after[0][1].results == []  # the next hook sees the filtered one
    assert response.elapsed_s is not None  # still metered after the hooks


@pytest.mark.parametrize("tool", ["search"], indirect=True)
def test_after_call_may_refuse_the_response(tool: Tool, called: list[str]) -> None:
    class RefuseResponse:
        def after_call(self, call: HookedCall, response: Any) -> Any:
            raise HookRefusedError("links to a blocked site")

    with pytest.raises(HookRefusedError, match="RefuseResponse: links to a blocked site"):
        _call(_router(WebRouter, [RefuseResponse()]), tool)


@pytest.mark.parametrize("tool", ["search"], indirect=True)
def test_after_call_must_return_the_same_type(tool: Tool, called: list[str]) -> None:
    class Wrong:
        def after_call(self, call: HookedCall, response: Any) -> Any:
            return {"results": []}

    with pytest.raises(ConfigurationError, match=r"Wrong\.after_call returned dict"):
        _call(_router(WebRouter, [Wrong()]), tool)


@pytest.mark.parametrize("tool", ["search"], indirect=True)
def test_a_coroutine_hook_on_the_sync_router_is_a_configuration_error(tool: Tool, called: list[str]) -> None:
    class Async:
        async def before_call(self, call: HookedCall) -> None:
            return None

    with pytest.raises(ConfigurationError, match="need AsyncWebRouter"):
        _call(_router(WebRouter, [Async()]), tool)
    assert called == []


async def test_the_async_router_awaits_coroutine_hooks(tool: Tool, called: list[str]) -> None:
    seen: list[str] = []

    class Async:
        async def before_call(self, call: HookedCall) -> None:
            seen.append(f"before:{call.tool}")

        async def after_call(self, call: HookedCall, response: Any) -> None:
            seen.append(f"after:{response.provider}")

    await _acall(_router(AsyncWebRouter, [Async()]), tool)
    assert seen == [f"before:{tool.name}", "after:third"]


async def test_an_async_refusal_stops_the_call(tool: Tool, called: list[str]) -> None:
    with pytest.raises(HookRefusedError, match="site-policy"):
        await _acall(_router(AsyncWebRouter, [Refuse()]), tool)
    assert called == []


# -- the request a hook sees is the one sent ---------------------------------


@pytest.mark.parametrize("tool", ["browse"], indirect=True)
def test_a_hook_sees_a_url_the_router_set(tool: Tool, called: list[str]) -> None:
    def route(req: RouteRequest) -> RouteDecision:
        return RouteDecision(providers={"browse": ["third"]}, params={"browse": {"start_url": "https://set.test/x"}})

    recorder = Recorder()
    _router(WebRouter, [recorder], router=route).browse("book a table")
    assert recorder.before[0].urls == ("https://set.test/x",)


@pytest.mark.parametrize("tool", ["search"], indirect=True)
def test_a_slow_hook_spends_the_calls_time_limit(tool: Tool, called: list[str], clock: Any) -> None:
    class Slow:
        def before_call(self, call: HookedCall) -> None:
            clock.sleep(5)

    with pytest.raises(DeadlineExceededError):
        _router(WebRouter, [Slow()]).search("who won", timeout=1)
    assert called == []


# -- every path that starts a backend ----------------------------------------


@pytest.mark.usefixtures("called")
@pytest.mark.parametrize("tool", list(PARAMS))
def test_run_holds_a_plan_to_the_hooks(tool: str) -> None:
    recorder, refuse = Recorder(), Refuse()
    router = _router(WebRouter, [recorder], router=chooser(tool))
    router.run(PROMPT)
    assert [call.tool for call in recorder.before] == [tool]
    assert [call.tool for call, _ in recorder.after] == [tool]
    with pytest.raises(HookRefusedError):
        _router(WebRouter, [refuse], router=chooser(tool)).run(PROMPT)


@pytest.mark.usefixtures("called")
async def test_an_async_run_is_held_to_the_hooks() -> None:
    with pytest.raises(HookRefusedError):
        await _router(AsyncWebRouter, [Refuse()], router=chooser("extract")).run(PROMPT)


@pytest.mark.parametrize("method", ["research", "browse"])
def test_a_submitted_job_is_held_to_the_hooks(
    method: str, fake_research_provider: Any, fake_browse_provider: Any, clock: Any
) -> None:
    recorder = Recorder()
    answer = getattr(WebRouter("fake", hooks=[recorder]), f"submit_{method}")("q").result()
    assert [call.tool for call in recorder.before] == [method]
    assert [response for _, response in recorder.after] == [answer]
    with pytest.raises(HookRefusedError):
        getattr(WebRouter("fake", hooks=[Refuse()]), f"submit_{method}")("q")


def test_a_refused_job_answer_is_logged_once(fake_research_provider: Any, clock: Any) -> None:
    # The fake answers inside the request that starts the run, so the answer is refused as the job is handed back.
    class RefuseAnswer:
        def after_call(self, call: HookedCall, response: Any) -> Any:
            raise HookRefusedError("no")

    router, kept = WebRouter("fake", hooks=[RefuseAnswer()]), Kept()
    router.log_spend(kept)
    with pytest.raises(HookRefusedError):
        router.submit_research("q")
    assert [entry.method for entry in kept.entries] == ["research"]


@pytest.mark.usefixtures("called")
async def test_a_planned_job_is_held_to_the_hooks() -> None:
    recorder = Recorder()
    router = _router(AsyncWebRouter, [recorder], router=chooser("research"))
    _, answer, _ = await router.submit_planned(await router.plan(PROMPT), None, 5.0)
    assert [call.tool for call in recorder.before] == ["research"]
    assert [response for _, response in recorder.after] == [answer.model_copy(update={"decision": None})]
    refusing = _router(AsyncWebRouter, [Refuse()], router=chooser("research"))
    with pytest.raises(HookRefusedError):
        await refusing.submit_planned(await refusing.plan(PROMPT), None, 5.0)


class _JobAfter:
    """An ``after_call`` that counts its runs and refuses, or hands on the answer with its text replaced."""

    def __init__(self, *, refuse: bool) -> None:
        self.refuse, self.runs = refuse, 0

    def _decide(self, response: Any) -> Any:
        self.runs += 1
        if self.refuse:
            raise HookRefusedError("no")
        return response.model_copy(update={"answer": "filtered"})


class _SyncJobAfter(_JobAfter):
    def after_call(self, call: HookedCall, response: Any) -> Any:
        return self._decide(response)


class _AsyncJobAfter(_JobAfter):
    async def after_call(self, call: HookedCall, response: Any) -> Any:
        await asyncio.sleep(0)  # a real suspension, so concurrent polls overlap inside the hook
        return self._decide(response)


@pytest.fixture
def pending_research(fake_research_provider: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """The fake run answers on its first poll, not inside the request that starts it."""
    monkeypatch.setattr(fake_research_provider, "polls_before_done", 1)


@pytest.mark.usefixtures("pending_research")
async def test_an_async_job_awaits_a_coroutine_after_call_once() -> None:
    hook, kept = _AsyncJobAfter(refuse=False), Kept()
    router = AsyncWebRouter("fake", hooks=[hook])
    router.log_spend(kept)
    job = await router.submit_research("q")
    assert hook.runs == 0 and job.progress.response is None
    polled = await asyncio.gather(job.astatus(), job.astatus(), job.astatus())
    assert hook.runs == 1, "concurrent polls of a finished job wait for one run of the hook"
    assert {progress.response.answer for progress in polled} == {"filtered"}
    assert (await job.aresult()).answer == "filtered" and job.progress.response.answer == "filtered"
    assert hook.runs == 1 and len(kept.entries) == 1


@pytest.mark.usefixtures("pending_research")
@pytest.mark.parametrize("hook_cls", [_SyncJobAfter, _AsyncJobAfter])
async def test_a_refused_async_job_answer_is_refused_on_every_poll_and_never_kept(hook_cls: type[_JobAfter]) -> None:
    hook, kept = hook_cls(refuse=True), Kept()
    router = AsyncWebRouter("fake", hooks=[hook])
    router.log_spend(kept)
    job = await router.submit_research("q")
    for poll in (job.astatus, job.astatus, job.aresult):
        with pytest.raises(HookRefusedError):
            await poll()
    assert hook.runs == 1
    assert job.progress.response is None, "the refused answer is never stored on the job"
    assert [entry.method for entry in kept.entries] == ["research"], "the run was billed, and logged once"


@pytest.mark.usefixtures("pending_research")
def test_a_refused_sync_job_answer_is_refused_on_every_poll_and_never_kept() -> None:
    hook = _SyncJobAfter(refuse=True)
    job = WebRouter("fake", hooks=[hook]).submit_research("q")
    for poll in (job.status, job.status, job.result):
        with pytest.raises(HookRefusedError):
            poll()
    assert hook.runs == 1 and job.progress.response is None


@pytest.mark.usefixtures("pending_research")
async def test_a_sync_poll_cannot_run_a_coroutine_after_call() -> None:
    hook = _AsyncJobAfter(refuse=False)
    job = await AsyncWebRouter("fake", hooks=[hook]).submit_research("q")
    with pytest.raises(ConfigurationError, match=r"astatus\(\) or aresult\(\)"):
        job.status()
    assert job.progress.response is None, "nothing the hook has not seen is kept"
    assert (await job.aresult()).answer == "filtered"


# -- the spend log -----------------------------------------------------------


@pytest.mark.parametrize("tool", ["search"], indirect=True)
def test_a_refused_response_is_still_logged(tool: Tool, called: list[str]) -> None:
    class RefuseResponse:
        def after_call(self, call: HookedCall, response: Any) -> Any:
            raise HookRefusedError("no")

    router, kept = _router(WebRouter, [RefuseResponse()]), Kept()
    router.log_spend(kept)
    with pytest.raises(HookRefusedError):
        router.search("who won")
    assert [(entry.method, entry.provider) for entry in kept.entries] == [("search", "third")]
