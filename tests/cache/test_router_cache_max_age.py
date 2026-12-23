"""``max_age`` means the same on search, extract and answer, on both routers."""

from __future__ import annotations

from typing import Any

import pytest

from tests.cache._routers import A, Build, Q, of
from tests.cache._stores import Clock
from web_router import AsyncWebRouter, InvalidParameterError, WebRouter

pytestmark = [
    pytest.mark.filterwarnings("ignore:WebRouter:RuntimeWarning"),  # the sync router, run by async tests
    pytest.mark.usefixtures("fake_provider", "fake_extract_provider", "fake_answer_provider"),
]
CALLS = {"search": Q, "extract": A, "answer": Q}


def _cache_of(response: Any) -> Any:
    return response.documents[0].cache if hasattr(response, "documents") else response.cache


@pytest.mark.parametrize("method", CALLS)
async def test_a_call_is_served_nothing_older_than_its_max_age(build: Build, method: str) -> None:
    clock = Clock()
    router = build("fake", clock=clock)

    async def status(**options: Any) -> tuple[str, str | None]:
        cache = _cache_of(await of(getattr(router, method)(CALLS[method], **options)))
        return cache.status, cache.reason

    await status()
    clock.now += 61
    assert await status(max_age=120) == ("hit", None)
    assert await status(max_age=60) == ("miss", None)
    assert await status(max_age=0) == ("miss", "max_age_0")
    assert await status(max_age=60) == ("hit", None)  # what max_age=0 fetched was stored


@pytest.mark.parametrize("router_type", [WebRouter, AsyncWebRouter])
@pytest.mark.parametrize("cache", [None, "memory"])
@pytest.mark.parametrize(
    ("method", "options"),
    [*((method, {}) for method in CALLS), ("search", {"data_apis_only": True})],
    ids=[*CALLS, "data_apis_only"],
)
async def test_a_bad_max_age_is_refused_with_or_without_a_cache(
    router_type: Any, cache: Any, method: str, options: dict[str, Any]
) -> None:
    router = router_type("fake", cache=cache)

    with pytest.raises(InvalidParameterError, match="max_age"):
        await of(getattr(router, method)(CALLS[method], max_age=-1, **options))


async def test_a_data_apis_only_search_reports_a_bypass(build: Build) -> None:
    response = await of(build("fake").search(Q, data_apis_only=True))

    assert (response.cache.status, response.cache.reason) == ("bypass", "data_apis_only")
