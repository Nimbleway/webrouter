"""The capabilities resource's ``keyless`` and ``raise_limits``: what runs with no key, what a key only lifts."""

from __future__ import annotations

import pytest

from web_router.mcp.tools import WebRouterTools
from web_router.registry_methods import keyless_by_method


def test_the_capabilities_say_what_runs_keyless_and_which_keys_only_raise_limits(
    tools: WebRouterTools, no_keys: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A backend `auto` runs keyless is under `keyless` and `raise_limits`, never `unlock`, for that method only."""
    monkeypatch.setenv("TAVILY_API_KEY", "set")
    capabilities = tools.capabilities()
    unlock, raise_limits = capabilities["unlock"], capabilities["raise_limits"]

    assert capabilities["keyless"] == keyless_by_method(), "the same map `webrouter providers` prints"
    assert capabilities["keyless"]["browser"] == ["local"]
    assert raise_limits["search"]["nimble"] == ["NIMBLE_API_KEY"]
    assert raise_limits["extract"]["firecrawl"] == ["FIRECRAWL_API_KEY"]
    assert raise_limits["extract"]["jina"] == ["JINA_API_KEY"], "an optional key is listed though jina is configured"
    assert "tavily" not in raise_limits["search"], "a backend with its key is not listed"
    assert "nimble" not in unlock["search"] and "firecrawl" not in unlock["extract"]
    assert unlock["search"]["firecrawl"] == ["FIRECRAWL_API_KEY"], "keyless for extract, not for search"
    assert unlock["live_data"]["nimble"] == ["NIMBLE_API_KEY"], "no keyless tier, so a key is needed"
    assert "under `keyless`" in tools.instructions() and "`raise_limits` the key" in tools.instructions()


def test_an_optional_key_set_leaves_raise_limits(
    tools: WebRouterTools, no_keys: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("JINA_API_KEY", "set")

    assert "jina" not in tools.capabilities()["raise_limits"]["extract"]
