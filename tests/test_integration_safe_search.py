"""Live checks that ``safe_search`` is taken by every backend that maps it, at each kind of level.

Needs credentials; skips without them. Run with: make test-integration
"""

from __future__ import annotations

import pytest

from tests.conftest import billing_aware
from tests.test_integration_answer import _answerers
from tests.test_integration_surface import _providers
from web_router import WebRouter

pytestmark = pytest.mark.integration

QUERY = "coffee brewing methods"
"""A query any filter lets through, so an empty page means the setting broke the call, not that it filtered."""

_SWITCH = {"off": False, "strict": True}
_OXYLABS = {"off": [{"key": "safe_search", "value": False}], "strict": [{"key": "safe_search", "value": True}]}
SENT = {
    "brave": {"off": "off", "strict": "strict"},
    "nimble": {"off": "off", "strict": "strict"},
    "specstream": {"off": "off", "strict": "strict"},
    "webiq": {"off": "off", "strict": "strict"},
    "octen": {"off": "off", "strict": "strict"},
    "tavily": _SWITCH,
    "tavily-litellm": _SWITCH,
    "firecrawl": _SWITCH,
    "exa": _SWITCH,
    "exa-mcp": _SWITCH,
    "exa-litellm": _SWITCH,
    "oxylabs": _OXYLABS,
}
"""What each backend is sent per level, written from its API reference rather than read from the code's table."""
ECHOES = {"nimble"}
"""The backends that report the level they applied."""


@pytest.mark.parametrize("provider", [p for p in _providers("safe_search") if p.id in SENT])
@pytest.mark.parametrize("level", ["off", "strict"])
def test_each_backend_takes_the_level_and_records_what_it_sent(provider: str, level: str) -> None:
    with WebRouter(provider) as router, billing_aware(provider):
        response = router.search(QUERY, max_results=3, safe_search=level)

    assert response.results, f"{provider} returned nothing at safe_search={level!r}"
    record = response.safe_search
    assert record is not None
    assert (record.requested, record.sent) == (level, SENT[provider][level])
    if provider in ECHOES:
        assert record.confirmed == level, f"{provider} confirmed {record.confirmed!r}"


@pytest.mark.parametrize("provider", _answerers("safe_search"))
def test_each_answer_backend_takes_strict(provider: str) -> None:
    with WebRouter(provider) as router, billing_aware(provider):
        response = router.answer("who won the 2022 FIFA World Cup final", safe_search="strict")

    assert response.answer
    assert response.safe_search is not None
    assert response.safe_search.sent == "strict"
