"""Attempt hooks: a refused backend is never reached, an admitted one is, and every attempt sent is reported.

Offline: the fake Exa fails first, so ``auto`` falls through to Tavily.
"""

from __future__ import annotations

import contextvars
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from tests.attempts_helpers import CHAIN, fake_backends
from web_router import AllProvidersFailedError, AsyncWebRouter, BudgetExceededError, WebRouter
from web_router.providers.tavily import TavilyProvider
from web_router.routing import Attempt, AttemptResult, attempt_hooks


def _restricted(attempt: Attempt) -> bool:
    return attempt.provider != "tavily"


def _permitted(attempt: Attempt) -> bool:
    return True


def test_a_restricted_key_never_reaches_the_second_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_backends(monkeypatch, 500)
    results: list[AttemptResult] = []
    with attempt_hooks(admit=_restricted, on_result=results.append), pytest.raises(AllProvidersFailedError) as caught:
        WebRouter(provider_config=CHAIN).search("q")
    assert calls.tavily == []
    assert "tavily" not in str(caught.value) and "tavily" not in caught.value.failures
    assert [(r.provider, r.error) for r in results] == [("exa", "500")]


def test_a_permitted_key_falls_through_to_it(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_backends(monkeypatch, 500)
    results: list[AttemptResult] = []
    with attempt_hooks(admit=_permitted, on_result=results.append):
        response = WebRouter(provider_config=CHAIN).search("q")
    assert response.provider == "tavily" and len(calls.tavily) == 1
    assert [(r.provider, r.error) for r in results] == [("exa", "500"), ("tavily", None)]


async def test_the_async_call_is_checked_and_reported_too(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_backends(monkeypatch, 500)
    results: list[AttemptResult] = []
    async with AsyncWebRouter(provider_config=CHAIN) as router:
        with attempt_hooks(admit=_restricted, on_result=results.append), pytest.raises(AllProvidersFailedError):
            await router.search("q")
        with attempt_hooks(on_result=results.append):
            await router.search("q")
    assert calls.tavily == [] and [r.provider for r in results] == ["exa", "exa"]
    assert [r.error for r in results] == ["500", None]


def test_a_result_holds_only_what_the_attempt_was(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_backends(monkeypatch, 500)
    results: list[AttemptResult] = []
    with attempt_hooks(on_result=results.append):
        WebRouter(provider_config=CHAIN).search("q")
    first, second = results
    assert (first.id, first.tool, first.mode) == ("search:exa", "search", None)
    assert second.id == "search:tavily" and second.seconds >= 0.0 and second.charged_usd >= 0.0
    assert "refused" not in repr(results), "an error's body never reaches a result"


def test_enclosing_hooks_still_apply(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_backends(monkeypatch, 500)
    outer: list[AttemptResult] = []
    inner: list[AttemptResult] = []
    restricted = attempt_hooks(admit=_restricted, on_result=outer.append)
    with restricted, attempt_hooks(admit=_permitted, on_result=inner.append), pytest.raises(AllProvidersFailedError):
        WebRouter(provider_config=CHAIN).search("q")
    assert calls.tavily == [] and outer == inner and len(inner) == 1


def test_a_named_backend_it_refuses_is_not_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_backends(monkeypatch)
    results: list[AttemptResult] = []
    with attempt_hooks(admit=_restricted, on_result=results.append), pytest.raises(BudgetExceededError):
        WebRouter(provider_config=CHAIN).search("q", provider="tavily")
    assert calls.tavily == [] and results == []


def test_a_named_backend_it_admits_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_backends(monkeypatch)
    results: list[AttemptResult] = []
    with attempt_hooks(admit=_restricted, on_result=results.append):
        WebRouter(provider_config=CHAIN).search("q", provider="exa")
    assert [(r.id, r.error) for r in results] == [("search:exa", None)]


def test_no_hooks_leave_the_call_as_it_was(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_backends(monkeypatch, 500)
    response = WebRouter(provider_config=CHAIN).search("q")
    assert response.provider == "tavily" and len(calls.tavily) == 1 and len(calls.exa) == 1


def test_a_nested_calls_attempts_are_reported_once(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_backends(monkeypatch)
    inner = WebRouter(provider_config=CHAIN)

    def tavily_asks_exa(self: object, req: object) -> object:
        return inner.search("q", provider="exa")

    monkeypatch.setattr(TavilyProvider, "search", tavily_asks_exa)
    results: list[AttemptResult] = []
    with attempt_hooks(on_result=results.append):
        WebRouter(provider_config=CHAIN).search("q", provider="tavily")
    assert len(calls.exa) == 1
    assert sorted(r.id for r in results) == ["search:exa", "search:tavily"], "each by the call that made it"


def test_an_attempt_that_makes_a_nested_call_runs_until_it_returns(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_backends(monkeypatch)
    inner = WebRouter(provider_config=CHAIN)

    def tavily_asks_exa_then_waits(self: object, req: object) -> object:
        response = inner.search("q", provider="exa")
        time.sleep(0.05)
        return response

    monkeypatch.setattr(TavilyProvider, "search", tavily_asks_exa_then_waits)
    results: list[AttemptResult] = []
    with attempt_hooks(on_result=results.append):
        WebRouter(provider_config=CHAIN).search("q", provider="tavily")
    assert next(r for r in results if r.id == "search:tavily").seconds >= 0.05


def test_hooks_leave_an_unbudgeted_response_as_it_was(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_backends(monkeypatch, 500, 500)
    plain = WebRouter(provider_config=CHAIN).search("q")
    with attempt_hooks(admit=_permitted, on_result=lambda result: None):
        hooked = WebRouter(provider_config=CHAIN).search("q")
    assert plain.decision is None and hooked.decision is None
    assert hooked.model_dump(exclude={"elapsed_s"}) == plain.model_dump(exclude={"elapsed_s"})


def test_a_call_in_a_thread_pool_is_held_only_when_its_context_is_copied(monkeypatch: pytest.MonkeyPatch) -> None:
    calls, wr = fake_backends(monkeypatch), WebRouter(provider_config=CHAIN)
    with attempt_hooks(admit=lambda attempt: False), ThreadPoolExecutor(1) as pool:
        copied = pool.submit(contextvars.copy_context().run, wr.search, "q")
        bare = pool.submit(wr.search, "q")
        with pytest.raises(AllProvidersFailedError):
            copied.result()
        assert bare.result().provider == "exa" and len(calls.exa) == 1, "a bare submit runs with no hooks"
