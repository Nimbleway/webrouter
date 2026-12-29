"""``max`` under ``on_result``: each member it starts is reported once in place of ``extract:max``, with its charge."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest

from tests.max_extract.conftest import URL, _member, _Recorder
from web_router import AsyncWebRouter, Budget, DeadlineExceededError, ProviderError, WebRouter
from web_router.routing import AttemptResult, attempt_hooks
from web_router.routing import raced as raced_module
from web_router.routing.budget_hooks import LEDGERS
from web_router.routing.ledger import Ledger
from web_router.types import ExtractRequest, ExtractResponse

PRICES = {"win": 0.01, "lose": 0.02, "spare": 0.04}


@pytest.fixture(autouse=True)
def priced(monkeypatch: pytest.MonkeyPatch) -> None:
    # No default for the snapshot: a start priced without the ledger's own fails here.
    monkeypatch.setattr(raced_module, "attempt_cost", lambda attempt, snapshot: PRICES.get(attempt.provider))


def _stating(member: Any, cost: float) -> None:
    """Make ``member`` answer with ``cost`` stated, as a backend that reports its bill does."""
    answer = member._answer

    def stated(self: Any, request: ExtractRequest, urls: list[str]) -> ExtractResponse:
        return answer(self, request, urls).model_copy(update={"cost_usd": cost})

    member._answer = stated


def _config(*names: str, **options: Any) -> dict[str, Any]:
    return {"max": {"chain": list(names), **options}}


def _charges(results: list[AttemptResult]) -> dict[str, float]:
    return {result.id: result.charged_usd for result in results}


def test_the_winner_and_a_started_loser_are_each_reported(members: _Recorder) -> None:
    _stating(_member(members, "win"), 0.005)
    _member(members, "lose", delay=0.3)
    results: list[AttemptResult] = []
    with WebRouter(provider_config=_config("win", "lose")) as wr, attempt_hooks(on_result=results.append):
        assert wr.extract(URL, provider="max").provider == "win"
    assert _charges(results) == {"extract:win": 0.005, "extract:lose": 0.02}, "stated, else estimated; no max row"


async def test_the_async_race_reports_its_cancelled_loser(members: _Recorder) -> None:
    _stating(_member(members, "win"), 0.005)
    _member(members, "lose", delay=0.3)
    results: list[AttemptResult] = []
    async with AsyncWebRouter(provider_config=_config("win", "lose")) as wr:
        with attempt_hooks(on_result=results.append):
            assert (await wr.extract(URL, provider="max")).provider == "win"
    assert _charges(results) == {"extract:win": 0.005, "extract:lose": 0.02}
    assert {r.id: r.error for r in results} == {"extract:win": None, "extract:lose": "CancelledError"}


def test_a_member_a_hedge_never_started_is_not_reported(members: _Recorder) -> None:
    _member(members, "win")
    _member(members, "spare")
    results: list[AttemptResult] = []
    with WebRouter(provider_config=_config("win", "spare", hedge=5.0)) as wr, attempt_hooks(on_result=results.append):
        wr.extract(URL, provider="max")
    assert members.started == ["win"] and _charges(results) == {"extract:win": 0.01}


async def test_a_member_still_held_back_at_the_deadline_is_not_reported(members: _Recorder) -> None:
    """The first member runs out the call's time: starting the rest then would charge for calls that are never sent."""
    _member(members, "win", raises=TimeoutError("read timed out"), delay=0.3)
    _member(members, "spare")
    config = _config("win", "spare", hedge=5.0)
    results: list[AttemptResult] = []

    def sync() -> None:
        with WebRouter(provider_config=config) as wr, attempt_hooks(on_result=results.append):
            wr.extract(URL, provider="max", timeout=0.25)

    with pytest.raises(DeadlineExceededError) as caught:
        await asyncio.to_thread(sync)
    async with AsyncWebRouter(provider_config=config) as awr:
        with pytest.raises(DeadlineExceededError) as acaught, attempt_hooks(on_result=results.append):
            await awr.extract(URL, provider="max", timeout=0.25)

    assert members.started == ["win", "win"]
    assert [result.id for result in results] == ["extract:win", "extract:win"]
    assert str(acaught.value) == str(caught.value)


async def test_a_member_whose_check_spent_the_last_of_the_time_is_not_reported(members: _Recorder) -> None:
    _member(members, "win", serves=0, delay=0.1)
    _member(members, "spare")
    results: list[AttemptResult] = []

    def slow_once_the_first_ended(attempt: Any) -> bool:
        if members.finished:
            time.sleep(0.3)
        return True

    hooks = attempt_hooks(admit=slow_once_the_first_ended, on_result=results.append)
    async with AsyncWebRouter(provider_config=_config("win", "spare", hedge=5.0)) as wr:
        with hooks, pytest.raises(ProviderError, match=r"spare.*0\.3s deadline"):
            await wr.extract(URL, provider="max", timeout=0.3)
    assert members.started == ["win"] and [result.id for result in results] == ["extract:win"]


def test_a_refused_member_is_not_reported(members: _Recorder) -> None:
    _member(members, "win")
    _member(members, "lose")
    results: list[AttemptResult] = []
    refuse = attempt_hooks(admit=lambda attempt: attempt.provider != "lose", on_result=results.append)
    with WebRouter(provider_config=_config("win", "lose")) as wr, refuse:
        wr.extract(URL, provider="max")
    assert _charges(results) == {"extract:win": 0.01}


class _RevokedAfterFirstAsk:
    """A policy that admits ``spare`` when the race is built, then revokes it while the first member runs."""

    def __init__(self) -> None:
        self.asked = 0

    def __call__(self, attempt: Any) -> bool:
        if attempt.provider != "spare":
            return True
        self.asked += 1
        return self.asked == 1


def test_a_member_revoked_behind_a_hedge_is_never_sent(members: _Recorder) -> None:
    _member(members, "win", delay=0.2)
    _member(members, "spare")
    results: list[AttemptResult] = []
    revoked = attempt_hooks(admit=_RevokedAfterFirstAsk(), on_result=results.append)
    with WebRouter(provider_config=_config("win", "spare", hedge=0.01)) as wr, revoked:
        response = wr.extract(URL, provider="max")
    assert response.provider == "win" and members.started == ["win"] and _charges(results) == {"extract:win": 0.01}


async def test_the_async_race_never_sends_a_member_revoked_behind_a_hedge(members: _Recorder) -> None:
    _member(members, "win", delay=0.2)
    _member(members, "spare")
    results: list[AttemptResult] = []
    revoked = attempt_hooks(admit=_RevokedAfterFirstAsk(), on_result=results.append)
    async with AsyncWebRouter(provider_config=_config("win", "spare", hedge=0.01)) as wr:
        with revoked:
            response = await wr.extract(URL, provider="max")
    assert response.provider == "win" and members.started == ["win"] and _charges(results) == {"extract:win": 0.01}


@pytest.mark.parametrize("held", [False, True], ids=["no call", "a budgeted call"])
def test_with_no_hooks_a_member_runs_unwrapped(held: bool) -> None:
    def call(request: ExtractRequest) -> ExtractResponse:
        raise AssertionError

    token = LEDGERS.set((Ledger(Budget(max_cost_usd=1.0)),) if held else ())
    try:
        assert raced_module.raced("win", ExtractRequest(urls=[URL]), call) is call
        assert raced_module.araced("win", ExtractRequest(urls=[URL]), call) is call  # type: ignore[arg-type]
    finally:
        LEDGERS.reset(token)
