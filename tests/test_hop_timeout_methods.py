"""A router's ``hop_timeout`` per method, and an attempt left uncapped as none after it could run."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from tests.conftest import FakeResearchProvider
from tests.deadline_helpers import _Clock
from tests.hop_helpers import SLOW, hop_clock, hop_members, hop_router
from web_router import AsyncWebRouter, DeadlineExceededError, InvalidParameterError, WebRouter
from web_router.providers._deadline import call_budget
from web_router.registry import register_research_provider, unregister_research_provider
from web_router.registry_answer import get_answer_provider_class
from web_router.routing import AttemptResult, attempt_hooks
from web_router.routing.attempts import CallRoute, call_route
from web_router.types import ResearchProgress, ResearchRequest
from web_router.types_answer import AnswerRequest, AnswerResponse

pytestmark = pytest.mark.usefixtures(hop_members.__name__)


def test_a_hop_is_capped_at_its_own_methods_seconds(hop_clock: _Clock) -> None:
    assert hop_router(hop_timeout={"search": 0.2, "extract": 9}).search("q", timeout=5).provider == "healthy"
    assert hop_clock.now == 0.2


def test_a_method_left_out_keeps_half_the_time_left(hop_clock: _Clock) -> None:
    assert hop_router(hop_timeout={"extract": 0.1}).search("q", timeout=1).provider == "healthy"
    assert hop_clock.now == 0.5


def test_changing_the_mapping_later_changes_nothing(hop_clock: _Clock) -> None:
    given = {"search": 0.2}
    router = hop_router(hop_timeout=given)
    given["search"] = 4
    router.search("q", timeout=5)
    assert hop_clock.now == 0.2


@pytest.mark.parametrize("value", [{"research": 5}, {"search": 0}, {"search": True}])
def test_a_mapping_refuses_other_methods_and_bad_seconds(value: Any) -> None:
    with pytest.raises(InvalidParameterError):
        WebRouter(hop_timeout=value)


async def test_a_long_research_run_outlasts_every_hop_timeout() -> None:
    class Long(FakeResearchProvider):
        name = "long"

        async def _astart(self, request: ResearchRequest) -> ResearchProgress:
            await asyncio.sleep(0.3)
            return self._start(request)

    register_research_provider("long", Long)
    register_research_provider("spare", type("Spare", (FakeResearchProvider,), {"name": "spare"}))
    try:
        config = {"auto": {"chain": {"research": ["long", "spare"]}}}
        router = AsyncWebRouter(
            provider_config=config, hop_timeout=dict.fromkeys(("search", "extract", "answer"), 0.05)
        )
        assert (await router.research("q")).provider == "long"
    finally:
        unregister_research_provider("long")
        unregister_research_provider("spare")


@pytest.mark.usefixtures(hop_clock.__name__)
def test_a_member_with_only_ones_after_it_that_could_not_run_is_not_capped() -> None:
    router = hop_router(chain=("slow", "healthy"), hop_timeout=0.2)
    assert router.search("q").provider == "healthy"
    with call_route(CallRoute(could_run=lambda attempt: attempt.provider != "healthy")):
        assert router.search("q").provider == "slow"


@pytest.mark.usefixtures(hop_clock.__name__)
def test_could_run_is_told_the_later_members_mode() -> None:
    asked: list[str] = []
    route = CallRoute(
        order={"search": ["slow", "healthy:deep"]}, could_run=lambda attempt: bool(asked.append(attempt.id))
    )
    with call_route(route):
        assert hop_router(chain=("slow", "healthy"), hop_timeout=0.2).search("q").provider == "slow"
    assert asked == ["search:healthy:deep"]


@pytest.mark.usefixtures(hop_clock.__name__)
def test_a_member_followed_only_by_another_mode_of_one_that_failed_is_not_capped() -> None:
    with call_route(CallRoute(order={"search": ["fails", "slow", "fails:deep"]})):
        assert hop_router(chain=("fails", "slow"), hop_timeout=0.2).search("q").provider == "slow"


BOTH_LISTS = {"include_domains": ["a.example"], "exclude_domains": ["b.example"]}


@pytest.mark.parametrize(
    ("fallback", "options", "answered"),
    [
        ("you", BOTH_LISTS, "linkup"),
        ("perplexity", BOTH_LISTS, "linkup"),
        ("you", {"include_domains": ["a.example"]}, "you"),
        ("perplexity", {"include_domains": ["a.example"]}, "perplexity"),
    ],
)
def test_a_slow_backend_is_waited_for_only_when_its_fallback_refuses_the_options(
    clock: _Clock, monkeypatch: pytest.MonkeyPatch, fallback: str, options: dict[str, Any], answered: str
) -> None:
    def slow(self: Any, request: AnswerRequest) -> AnswerResponse:
        clock.sleep(budget := call_budget(SLOW))
        if budget < SLOW:
            raise TimeoutError("read timed out")
        return AnswerResponse(provider=self.name, query=request.query, answer="a")

    def quick(self: Any, request: AnswerRequest) -> AnswerResponse:
        return AnswerResponse(provider=self.name, query=request.query, answer="a")

    monkeypatch.setattr(get_answer_provider_class("linkup"), "_answer", slow)
    monkeypatch.setattr(get_answer_provider_class(fallback), "_answer", quick)
    chain = ["linkup", fallback]
    config = {"auto": {"chain": {"answer": chain}}, **{name: {"api_key": "k"} for name in chain}}
    assert WebRouter(provider_config=config, hop_timeout=0.2).answer("q", **options).provider == answered


@pytest.mark.usefixtures(hop_clock.__name__)
def test_an_admit_hook_is_not_asked_ahead_of_a_members_turn() -> None:
    asked: list[str] = []
    with attempt_hooks(admit=lambda attempt: not asked.append(attempt.provider)):
        assert hop_router(chain=("healthy", "slow"), hop_timeout=5).search("q").provider == "healthy"
    assert asked == ["healthy"]


@pytest.mark.parametrize("provider", [None, "hangs"], ids=["auto", "named"])
async def test_an_attempt_in_flight_at_the_calls_deadline_is_reported_as_failed(provider: str | None) -> None:
    results: list[AttemptResult] = []
    router = hop_router(AsyncWebRouter, chain=("hangs",))
    with attempt_hooks(on_result=results.append), pytest.raises(DeadlineExceededError):
        await router.search("q", provider=provider, timeout=0.1)
    assert [(result.provider, result.error) for result in results] == [("hangs", "DeadlineExceededError")]
