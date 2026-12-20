"""Live checks that ``safe_search`` is taken by every backend that maps it, at each kind of level.

Needs credentials; skips without them. Run with: make test-integration
"""

from __future__ import annotations

import pytest

from tests.conftest import billing_aware
from tests.test_integration_answer import _answerers
from tests.test_integration_surface import _providers
from web_router import WebRouter
from web_router.providers._safe_search import SAFE_SEARCH

pytestmark = pytest.mark.integration

QUERY = "coffee brewing methods"
"""A query any filter lets through, so an empty page means the setting broke the call, not that it filtered."""


@pytest.mark.parametrize("provider", [p for p in _providers("safe_search") if p.id in SAFE_SEARCH])
@pytest.mark.parametrize("level", ["off", "strict"])
def test_each_backend_takes_the_level_and_records_what_it_sent(provider: str, level: str) -> None:
    with WebRouter(provider) as router, billing_aware(provider):
        response = router.search(QUERY, max_results=3, safe_search=level)

    assert response.results, f"{provider} returned nothing at safe_search={level!r}"
    record = response.safe_search
    assert record is not None
    assert (record.requested, record.sent) == (level, SAFE_SEARCH[provider].levels[level][1])
    if SAFE_SEARCH[provider].echo:
        assert record.confirmed == level, f"{provider} confirmed {record.confirmed!r}"


@pytest.mark.parametrize("provider", _answerers("safe_search"))
def test_each_answer_backend_takes_strict(provider: str) -> None:
    with WebRouter(provider) as router, billing_aware(provider):
        response = router.answer("who won the 2022 FIFA World Cup final", safe_search="strict")

    assert response.answer
    assert response.safe_search is not None
    assert response.safe_search.sent == "strict"
