"""On ``auto``, a call that sets ``optimize_for`` picks its own vendor, so it neither reads the cache nor writes to
it. A call that names its vendor leaves a goal nothing to order, and ``max`` asks every member, so each is cached as
if it set none. Offline."""

from __future__ import annotations

from typing import Any

import pytest

from tests.cache._routers import A, Build, Q, of
from web_router import InvalidParameterError

GOALS = ["balanced", "cost", "speed", "quality"]


@pytest.fixture(params=["search", "answer", "extract"])
def call(request: pytest.FixtureRequest, build: Build, monkeypatch: pytest.MonkeyPatch) -> Any:
    """One cached method on a router over its fake backend: what calls it, what ``cache`` said, how often it went
    live."""
    method = request.param
    fake = request.getfixturevalue({"search": "fake_provider"}.get(method, f"fake_{method}_provider"))
    respond, went_live = fake._respond if method != "answer" else fake._answer, []

    def counted(self: Any, *args: Any) -> Any:
        went_live.append(args)
        return respond(self, *args)

    monkeypatch.setattr(fake, "_answer" if method == "answer" else "_respond", counted)
    router = build("auto", router={"provider_config": {"auto": {"chain": ["fake"]}}})

    async def run(**names: Any) -> tuple[Any, int]:
        response = await of(getattr(router, method)(A if method == "extract" else Q, **names))
        said = response.documents[0].cache if method == "extract" else response.cache
        return said, len(went_live)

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


@pytest.mark.parametrize("goal", GOALS)
async def test_a_named_vendor_is_served_the_entry_whatever_the_goal(call: Any, goal: str) -> None:
    await call(vendor="fake")

    cache, live = await call(vendor="fake", optimize_for=goal)

    assert (cache.status, live) == ("hit", 1)


@pytest.mark.parametrize("goal", GOALS)
async def test_what_a_named_vendor_fetched_under_a_goal_is_stored(call: Any, goal: str) -> None:
    await call(vendor="fake", optimize_for=goal)

    cache, live = await call(vendor="fake")

    assert (cache.status, live) == ("hit", 1)


async def test_an_invalid_goal_is_refused_on_a_named_vendor_the_cache_holds(call: Any) -> None:
    await call(vendor="fake")

    with pytest.raises(InvalidParameterError, match="optimize_for"):
        await call(vendor="fake", optimize_for="fastest")


@pytest.mark.parametrize("goal", GOALS)
async def test_max_asks_every_backend_so_a_goal_leaves_its_entry_in_use(
    build: Build, fake_extract_provider: Any, goal: str
) -> None:
    router = build("max", router={"provider_config": {"auto": {"chain": ["fake"]}}})

    stored = await of(router.extract(A, optimize_for=goal))
    served = await of(router.extract(A))
    again = await of(router.extract(A, optimize_for=goal))

    assert [r.documents[0].cache.status for r in (stored, served, again)] == ["miss", "hit", "hit"]
