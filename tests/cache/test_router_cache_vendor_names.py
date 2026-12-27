"""``vendor=`` and ``vendor_options=`` are resolved before a cache key or a request is built. Offline."""

from __future__ import annotations

from typing import Any

import pytest

from tests.cache._routers import Build, Q, of


@pytest.mark.parametrize(("first", "second"), [("provider", "vendor"), ("vendor", "provider")])
async def test_either_name_reads_the_same_search_entry(
    build: Build, fake_provider: Any, first: str, second: str
) -> None:
    router = build("fake")

    live = await of(router.search(Q, **{first: "fake"}))
    hit = await of(router.search(Q, **{second: "fake"}))

    assert (live.cache.status, hit.cache.status) == ("miss", "hit")
    assert len(router.get_provider("fake").requests) == 1


@pytest.mark.parametrize("name", ["provider_options", "vendor_options"])
async def test_either_options_name_bypasses_the_search_cache(build: Build, fake_provider: Any, name: str) -> None:
    router = build("fake")

    response = await of(router.search(Q, **{name: {"x": 1}}))

    assert (response.cache.status, response.cache.reason) == ("bypass", "provider_options")
    assert router.get_provider("fake").requests[0].provider_options == {"x": 1}


async def test_either_name_sends_the_same_research_request(build: Build, fake_research_provider: Any) -> None:
    """Research is never cached, so both calls reach the backend, with one request between them."""
    router = build("fake")

    await of(router.research(Q, provider="fake", provider_options={"x": 1}))
    await of(router.research(Q, vendor="fake", vendor_options={"x": 1}))

    old, new = router.get_research_provider("fake").requests
    assert old == new


@pytest.mark.parametrize("method", ["search", "research", "submit_research"])
@pytest.mark.parametrize(
    "names", [{"provider": "fake", "vendor": "fake"}, {"provider_options": {}, "vendor_options": {}}]
)
async def test_a_cached_router_refuses_both_names(
    build: Build, fake_provider: Any, fake_research_provider: Any, method: str, names: dict[str, Any]
) -> None:
    router = build("fake")

    with pytest.raises(TypeError, match="not both"):
        await of(getattr(router, method)(Q, **names))
