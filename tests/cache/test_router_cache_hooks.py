"""A router with policy hooks neither reads nor writes the response cache, on either router."""

from __future__ import annotations

from typing import Any

import pytest

from tests.cache._routers import A, Q, of
from tests.hook_helpers import Refuser
from web_router import AsyncWebRouter, WebRouter
from web_router.cache import AsyncMemoryCacheStore, Cache, MemoryCacheStore
from web_router.hooks import policy_call
from web_router.hooks_attempts import checking_attempts

pytestmark = pytest.mark.filterwarnings("ignore:WebRouter:RuntimeWarning")  # the sync router, run by async tests

BYPASS = ("bypass", "governance")


@pytest.fixture(params=[False, True], ids=["sync", "async"])
def routers(request: pytest.FixtureRequest, fake_provider: Any, fake_extract_provider: Any) -> Any:
    """Routers that share one store: ``routers()`` builds a plain one, ``routers(hook)`` one with that hook."""
    store = AsyncMemoryCacheStore() if request.param else MemoryCacheStore()
    kind = AsyncWebRouter if request.param else WebRouter

    def _build(*hooks: Any) -> Any:
        return kind("fake", cache=Cache(store), hooks=hooks)

    return _build


def _status(response: Any) -> tuple[str, str | None]:
    return response.cache.status, response.cache.reason


def _pages(response: Any) -> list[tuple[str, str | None]]:
    return [_status(page) for page in response.documents]


async def test_a_stored_answer_is_not_served_to_a_router_with_hooks(routers: Any) -> None:
    plain, hook = routers(), Refuser()
    await of(plain.search(Q))
    await of(plain.extract(A))
    hooked = routers(hook)

    searched, extracted = await of(hooked.search(Q)), await of(hooked.extract(A))

    assert _status(searched) == BYPASS and _pages(extracted) == [BYPASS]
    assert [call.method for call in hook.calls] == ["search", "extract"]  # each went live, past the hook


async def test_a_router_with_hooks_leaves_nothing_in_a_shared_store(routers: Any) -> None:
    hooked = routers(Refuser())
    await of(hooked.search(Q))
    await of(hooked.extract(A))
    plain = routers()

    assert _status(await of(plain.search(Q))) == ("miss", None)
    assert _pages(await of(plain.extract(A))) == [("miss", None)]


async def test_a_refused_call_stays_refused_though_its_answer_is_stored(routers: Any) -> None:
    plain = routers()
    await of(plain.search("a secret"))

    with pytest.raises(Exception, match="secret in the call"):
        await of(routers(Refuser()).search("a secret"))


async def test_a_router_without_hooks_still_caches(routers: Any) -> None:
    plain = routers()
    await of(plain.search(Q))
    await of(plain.extract(A))

    assert _status(await of(routers().search(Q)))[0] == "hit"
    assert _pages(await of(routers().extract(A)))[0][0] == "hit"


async def test_a_call_checked_by_hooks_outside_the_router_skips_its_cache(routers: Any) -> None:
    plain = routers()
    await of(plain.search(Q))

    with checking_attempts([Refuser()], policy_call("search", {"query": Q})):
        assert _status(await of(plain.search(Q))) == BYPASS
    assert _status(await of(plain.search(Q)))[0] == "hit"
