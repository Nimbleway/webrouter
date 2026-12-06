"""A router's ``extra_modes`` for browse: a browse agent's model offered as a vendor mode of its backend."""

from __future__ import annotations

import pytest

from web_router import WebRouter
from web_router.routing.candidates import build_candidates
from web_router.types import BrowseRequest

MODE = "browser-use-claude-sonnet-5"
BROWSE = {"browse": BrowseRequest(task="t", start_url="https://example.com")}


@pytest.fixture(autouse=True)
def _browse_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BROWSER_USE_API_KEY", "test-key")


def test_a_browse_mode_the_router_names_follows_its_backend() -> None:
    found = build_candidates(WebRouter(), BROWSE, extra_modes={"browser-use": [MODE]})
    ids = [c.id for c in found.candidates if c.provider == "browser-use"]
    assert ids == ["browse:browser-use", f"browse:browser-use:{MODE}"]


def test_no_browse_mode_is_offered_unless_named() -> None:
    found = build_candidates(WebRouter(), BROWSE, modes=True)
    assert not [c for c in found.candidates if c.tool == "browse" and c.mode]


def test_a_browse_request_already_in_a_mode_is_offered_no_other() -> None:
    pinned = {"browse": BROWSE["browse"].model_copy(update={"mode": MODE})}
    found = build_candidates(WebRouter(), pinned, extra_modes={"browser-use": ["browser-use-gemini-flash-lite-latest"]})
    assert not [c for c in found.candidates if c.tool == "browse" and c.mode]
