"""A call that sets ``optimize_for`` picks its own vendor, so it neither reads the cache nor writes to it. Offline."""

from __future__ import annotations

from typing import Any

import pytest

from tests.cache._routers import A, Build, Q, of
from web_router import InvalidParameterError

GOALS = ["balanced", "cost", "speed", "quality"]


@pytest.fixture(params=["search", "answer", "extract"])
def call(request: pytest.FixtureRequest, build: Build) -> Any:
    """One cached method on a router over its fake backend: what calls it, what ``cache`` said, how often it went
    live."""
    method = request.param
    request.getfixturevalue({"search": "fake_provider"}.get(method, f"fake_{method}_provider"))
    router = build("fake")

    async def run(**names: Any) -> tuple[Any, int]:
        response = await of(getattr(router, method)(A if method == "extract" else Q, **names))
        if method == "extract":
            return response.documents[0].cache, len(router.get_extract_provider("fake").calls)
        backend = router.get_provider("fake") if method == "search" else router.get_answer_provider("fake")
        return response.cache, len(backend.requests)

    return run


@pytest.mark.parametrize("goal", GOALS)
async def test_a_goal_is_never_served_an_entry_stored_without_it(call: Any, goal: str) -> None:
    await call()

    cache, live = await call(optimize_for=goal)

    assert (cache.status, cache.reason) == ("bypass", "unkeyed_param")
    assert live == 2


@pytest.mark.parametrize("goal", GOALS)
async def test_what_a_goal_fetched_is_not_stored(call: Any, goal: str) -> None:
    await call(optimize_for=goal)

    cache, live = await call()

    assert cache.status == "miss"
    assert live == 2


async def test_an_invalid_goal_is_refused_though_the_cache_holds_the_answer(call: Any) -> None:
    await call()
    hit, live = await call()
    assert (hit.status, live) == ("hit", 1)

    with pytest.raises(InvalidParameterError, match="optimize_for"):
        await call(optimize_for="fastest")
