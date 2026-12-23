"""What a router's cache never keeps: a response that is not what its key says, or that a live chain passes over."""

from __future__ import annotations

import pytest

from tests._search_index_fakes import Sent, sent_fixture  # noqa: F401  the backends with an index, on a stub
from tests.cache._routers import Build, Q, of

pytestmark = pytest.mark.filterwarnings("ignore:WebRouter:RuntimeWarning")  # the sync router, run by async tests


async def test_a_search_that_fell_back_from_its_index_is_not_stored(sent: Sent, build: Build) -> None:
    router = build("auto", router={"provider_config": {"auto": {"chain": ["exa", "tavily"]}}})
    sent.failing = {"tavily"}  # the only one of the two with a finance index
    general = await of(router.search(Q, index="finance"))
    sent.failing = set()
    finance = await of(router.search(Q, index="finance"))
    again = await of(router.search(Q, index="finance"))

    assert (general.provider, general.index, general.cache.status) == ("exa", None, "miss")
    assert (finance.provider, finance.index, finance.cache.status) == ("tavily", "finance", "miss")
    assert (again.index, again.cache.status) == ("finance", "hit")
