"""``cache_key`` reads a call's newer names as the older ones, and keys no call that sets a goal. Offline."""

from __future__ import annotations

from typing import Any

import pytest

from web_router import cache_key
from web_router.cache import UncacheableCallError

CALLS: dict[str, dict[str, Any]] = {
    "search": {"query": "nvidia q3 earnings"},
    "answer": {"query": "nvidia q3 earnings"},
    "extract": {"url": "https://example.com/a", "format": "markdown"},
}


@pytest.mark.parametrize("tool", CALLS)
def test_vendor_keys_as_provider_does(tool: str) -> None:
    expected = cache_key(tool, {**CALLS[tool], "provider": "exa"})

    assert cache_key(tool, {**CALLS[tool], "vendor": "exa"}) == expected
    assert cache_key(tool, {**CALLS[tool], "vendor": None, "vendor_options": {}}) == expected


@pytest.mark.parametrize("tool", CALLS)
def test_vendor_options_are_refused_as_provider_options_are(tool: str) -> None:
    with pytest.raises(UncacheableCallError) as refused:
        cache_key(tool, {**CALLS[tool], "vendor_options": {"x": 1}})

    assert refused.value.reason == "provider_options"


@pytest.mark.parametrize("tool", CALLS)
@pytest.mark.parametrize(
    "names", [{"provider": "exa", "vendor": "exa"}, {"provider_options": {}, "vendor_options": {}}]
)
def test_both_names_of_one_option_are_refused(tool: str, names: dict[str, Any]) -> None:
    with pytest.raises(TypeError, match="not both"):
        cache_key(tool, {**CALLS[tool], **names})


@pytest.mark.parametrize("tool", CALLS)
@pytest.mark.parametrize("name, value", [("optimize_for", "cost"), ("optimize_for", "speed"), ("prefer", "cheap")])
def test_a_call_that_sets_a_goal_has_no_key(tool: str, name: str, value: str) -> None:
    """A goal can change which vendor answers, so such a call is never stored under a key another goal reads."""
    with pytest.raises(UncacheableCallError) as refused:
        cache_key(tool, {**CALLS[tool], name: value})

    assert refused.value.reason == "unkeyed_param"
