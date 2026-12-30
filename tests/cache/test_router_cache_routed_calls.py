"""A cache hit is a routed call: whatever wraps one sees it, and one on the call as made asks no router, budget or
backend."""

from __future__ import annotations

from typing import Any

import pytest

from tests.cache._routers import A, B, Build, Q, of
from web_router import AsyncWebRouter, Budget, WebRouter
from web_router.routing import AttemptResult, attempt_hooks

pytestmark = [
    pytest.mark.filterwarnings("ignore:WebRouter:RuntimeWarning"),  # the sync router, run by async tests
    pytest.mark.usefixtures("fake_provider", "fake_extract_provider", "fake_answer_provider"),
]
CALLS = {"search": Q, "extract": A, "answer": Q}


def _spied(router: Any) -> list[Any]:
    """The responses that come out of the router's one method for a routed call, in order."""
    name = "_arouted" if isinstance(router, AsyncWebRouter) else "_routed"
    routed, seen = getattr(router, name), []

    def spy(*args: Any) -> Any:
        response = routed(*args)
        if isinstance(router, WebRouter):
            seen.append(response)
            return response

        async def awaited() -> Any:
            seen.append(await response)
            return seen[-1]

        return awaited()

    setattr(router, name, spy)
    return seen


@pytest.mark.parametrize("method", CALLS)
async def test_a_hit_comes_out_of_the_routed_call_like_a_miss(build: Build, method: str, tmp_path: Any) -> None:
    router = build("fake")
    log, seen = router.log_spend(tmp_path / "spend.jsonl"), _spied(router)
    lived: list[str] = []
    name = "_arun_live" if isinstance(router, AsyncWebRouter) else "_run_live"
    live = getattr(router, name)
    setattr(router, name, lambda *args: lived.append(method) or live(*args))

    await of(getattr(router, method)(CALLS[method]))
    await of(getattr(router, method)(CALLS[method], budget=Budget(max_cost_usd=0.0)))

    assert len(seen) == 2 and lived == [method]  # past the cache once: no router, budget or backend on the hit
    assert (seen[1].cost_usd, seen[1].cost_source) == (0.0, "cached")
    assert [entry.cost_source == "cached" for entry in log.entries()] == [False, True]


@pytest.mark.parametrize("router_type", [WebRouter, AsyncWebRouter])
async def test_with_no_cache_each_call_is_routed_once(router_type: Any) -> None:
    router = router_type("fake", cache=None)
    seen = _spied(router)
    for _ in range(2):
        await of(router.search(Q))

    assert len(seen) == 2 and all(response.cache is None for response in seen)


async def test_an_extract_of_hits_and_misses_is_one_routed_call(build: Build) -> None:
    router = build("fake")
    await of(router.extract(A))
    seen = _spied(router)
    await of(router.extract([A, B]))

    assert [[page.cache.status for page in response.documents] for response in seen] == [["hit", "miss"]]


async def test_a_hit_asks_admit_and_never_reports_a_result(build: Build) -> None:
    router = build("fake")
    await of(router.search(Q))
    asked: list[str] = []
    results: list[AttemptResult] = []

    def admit(attempt: Any) -> bool:
        asked.append(attempt.provider)
        return True

    with attempt_hooks(admit=admit, on_result=results.append):
        hit = await of(router.search(Q))

    assert hit.cache.status == "hit" and asked == ["fake"] and results == []
