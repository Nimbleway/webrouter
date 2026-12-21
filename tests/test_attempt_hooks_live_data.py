"""Attempt hooks over ``live_data``: a refused backend never runs, an admitted one is reported once.

``fake`` (``tests/_live_data_fake.py``) stands in for a vendor; nothing is sent.
"""

from __future__ import annotations

from typing import Any

import pytest

from tests._live_data_fake import FakeLiveDataProvider
from web_router import (
    AsyncWebRouter,
    Budget,
    BudgetExceededError,
    GovernanceViolation,
    ProviderError,
    SharedBudget,
    WebRouter,
)
from web_router.routing import Attempt, AttemptResult, attempt_hooks
from web_router.routing.budget import budget_scope
from web_router.routing.budget_hooks import LEDGERS
from web_router.types import SearchRequest
from web_router.types_live_data import LiveDataRequest

INPUTS = {"url": "https://example.com/p/1"}


class Seen:
    """An admit hook that notes every attempt it is asked about, and refuses ``refused``'s backend."""

    def __init__(self, refused: str | None = None) -> None:
        self.asked: list[str] = []
        self.refused = refused

    def __call__(self, attempt: Attempt) -> bool:
        self.asked.append(attempt.id)
        return attempt.provider != self.refused


def test_a_refused_backend_never_runs(fake_live_data_provider: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[LiveDataRequest] = []
    monkeypatch.setattr(FakeLiveDataProvider, "run", lambda self, req: ran.append(req))
    results: list[AttemptResult] = []
    with attempt_hooks(admit=Seen(refused="fake"), on_result=results.append), pytest.raises(GovernanceViolation):
        WebRouter().live_data("books_pdp", INPUTS, provider="fake")
    assert ran == [] and results == []


def test_an_admitted_run_is_checked_once_and_reported(fake_live_data_provider: Any) -> None:
    seen, results = Seen(), []
    with attempt_hooks(admit=seen, on_result=results.append):
        response = WebRouter().live_data("books_pdp", INPUTS, provider="fake")
    assert response.records and seen.asked == ["live_data:fake"]
    [result] = results
    assert (result.id, result.tool, result.provider, result.error) == ("live_data:fake", "live_data", "fake", None)


def test_a_failed_run_is_reported_with_how_it_failed(
    fake_live_data_provider: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(FakeLiveDataProvider, "run_raises", RuntimeError("HTTP 503: down"))
    results: list[AttemptResult] = []
    with attempt_hooks(on_result=results.append), pytest.raises(ProviderError):
        WebRouter().live_data("books_pdp", INPUTS, provider="fake")
    assert [r.provider for r in results] == ["fake"] and results[0].error is not None


async def test_the_async_run_is_checked_and_reported(fake_live_data_provider: Any) -> None:
    seen, results = Seen(), []
    async with AsyncWebRouter() as router:
        with attempt_hooks(admit=seen, on_result=results.append):
            await router.live_data("books_pdp", INPUTS, provider="fake")
        with attempt_hooks(admit=Seen(refused="fake")), pytest.raises(GovernanceViolation):
            await router.live_data("books_pdp", INPUTS, provider="fake")
    assert seen.asked == ["live_data:fake"] and len(results) == 1


def test_a_run_inside_a_call_that_holds_it_is_not_checked_twice(fake_live_data_provider: Any) -> None:
    router, seen, results = WebRouter(), Seen(), []
    request = LiveDataRequest(source="books_pdp", inputs=INPUTS)
    held = budget_scope(Budget(), "live_data", FakeLiveDataProvider(), request, router)  # type: ignore[arg-type]
    with attempt_hooks(admit=seen, on_result=results.append), held:
        router.live_data("books_pdp", INPUTS, provider="fake")
    assert seen.asked == ["live_data:fake"] and len(results) == 1, "the enclosing call charges it, once"


def test_a_run_with_no_hooks_in_a_budgeted_call_opens_no_scope(
    fake_live_data_provider: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    depths: list[int] = []
    respond = FakeLiveDataProvider._respond

    def noted(self: FakeLiveDataProvider, request: LiveDataRequest) -> Any:
        depths.append(len(LEDGERS.get()))
        return respond(self, request)

    monkeypatch.setattr(FakeLiveDataProvider, "_respond", noted)
    router, request = WebRouter(), SearchRequest(query="q")
    with budget_scope(Budget(max_cost_usd=1.0), "search", object(), request, router):
        response = router.live_data("books_pdp", INPUTS, provider="fake")
    assert response.records and depths == [1], "the run is the enclosing call's own business, as before hooks"


def test_a_run_inside_another_calls_attempt_is_checked(
    fake_live_data_provider: Any, fake_provider: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    router = WebRouter()

    def search_that_runs_live_data(self: Any, request: Any) -> Any:
        return router.live_data("books_pdp", INPUTS, provider="fake")

    monkeypatch.setattr(fake_provider, "search", search_that_runs_live_data)
    with attempt_hooks(admit=lambda attempt: attempt.tool != "live_data"), pytest.raises(GovernanceViolation):
        router.search("q", provider="fake")


def test_a_spent_shared_budget_refuses_the_run(fake_live_data_provider: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[LiveDataRequest] = []
    monkeypatch.setattr(FakeLiveDataProvider, "run", lambda self, req: ran.append(req))
    results: list[AttemptResult] = []
    spent = SharedBudget(Budget(max_cost_usd=0.0))
    with spent, attempt_hooks(on_result=results.append), pytest.raises(BudgetExceededError):
        WebRouter().live_data("books_pdp", INPUTS, provider="fake")
    assert ran == [] and results == []
