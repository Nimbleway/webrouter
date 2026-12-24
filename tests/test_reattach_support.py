"""What each job backend declares about reattaching, and the refusals that follow from it."""

from __future__ import annotations

from importlib import import_module
from typing import Any

import pytest

from web_router import InvalidParameterError, ReattachUnsupportedError, UnsupportedParameterError, WebRouter
from web_router.providers.auto import AutoBrowseProvider, AutoResearchProvider
from web_router.registry import _BUILTIN_BROWSE_PROVIDERS, _BUILTIN_RESEARCH_PROVIDERS
from web_router.types import BrowseRequest, ResearchRequest

# Written out by hand from each vendor's API, not read from the classes: every one of these polls and cancels a run
# by its id, and `auto` cannot, because its ids live in the router that started them.
LOOKUP = frozenset({"lookup"})
EXPECTED = {
    "research": {name: LOOKUP for name in ("nimble", "parallel", "perplexity", "linkup", "you")}
    | {"auto": frozenset(), "diffbot": frozenset()},
    "browse": {name: LOOKUP for name in ("anchor", "browser-use", "browserbase", "skyvern")} | {"auto": frozenset()},
}
_TABLES = {"research": _BUILTIN_RESEARCH_PROVIDERS, "browse": _BUILTIN_BROWSE_PROVIDERS}


def test_every_registered_job_backend_has_a_stated_expectation() -> None:
    assert {kind: set(table) for kind, table in _TABLES.items()} == {kind: set(e) for kind, e in EXPECTED.items()}


@pytest.mark.parametrize(("kind", "name"), [(kind, name) for kind, expected in EXPECTED.items() for name in expected])
def test_each_job_backend_declares_what_its_api_offers(kind: str, name: str) -> None:
    module, cls_name, _extra = _TABLES[kind][name]
    assert getattr(import_module(module), cls_name).reattachment() == EXPECTED[kind][name]


def test_the_default_follows_resumable(fake_research_provider: Any) -> None:
    assert fake_research_provider.reattachment() == {"lookup"}
    fake_research_provider.resumable = False
    try:
        assert fake_research_provider.reattachment() == frozenset()
    finally:
        fake_research_provider.resumable = True


@pytest.mark.parametrize(
    ("provider_cls", "request_"),
    [(AutoResearchProvider, ResearchRequest(query="q")), (AutoBrowseProvider, BrowseRequest(task="t"))],
)
async def test_auto_refuses_and_says_which_backend_to_name(provider_cls: Any, request_: Any) -> None:
    provider = provider_cls(chain=["fake"])
    with pytest.raises(ReattachUnsupportedError, match="known only to the router that started them"):
        provider.reattach(request_, "fake:job-1")
    with pytest.raises(ReattachUnsupportedError, match="known only to the router that started them"):
        await provider.areattach(request_, "fake:job-1")


@pytest.mark.parametrize(
    ("resumable", "reason"),
    [(True, "does not look a run up by its job id"), (False, "answers inside the request that starts the run")],
)
def test_a_backend_that_opts_out_gets_its_own_reason_not_autos(
    fake_research_provider: Any, monkeypatch: pytest.MonkeyPatch, resumable: bool, reason: str
) -> None:
    monkeypatch.setattr(fake_research_provider, "reattach_support", frozenset())
    monkeypatch.setattr(fake_research_provider, "resumable", resumable)
    with WebRouter("fake") as router, pytest.raises(ReattachUnsupportedError, match=reason) as refused:
        router.reattach_research("job-1", "q", provider="fake")
    assert "auto" not in str(refused.value)
    assert router.get_research_provider("fake").polls == 0


@pytest.mark.parametrize("job_id", ["", "   "])
def test_a_blank_job_id_is_refused_before_any_request(fake_research_provider: Any, job_id: str) -> None:
    with WebRouter("fake") as router, pytest.raises(InvalidParameterError, match="job_id"):
        router.reattach_research(job_id, "q", provider="fake")
    assert router.get_research_provider("fake").polls == 0


def test_a_supported_reattach_polls_once_and_starts_nothing(fake_research_provider: Any) -> None:
    with WebRouter("fake") as router:
        job = router.reattach_research("job-1", "q", provider="fake")
        backend = router.get_research_provider("fake")
        assert (backend.polls, backend.requests, job.state) == (1, [], "completed")


def test_an_argument_the_backend_does_not_take_is_refused_before_any_request(
    fake_research_provider: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fake_research_provider, "supported_parameters", frozenset({"query"}))
    with WebRouter("fake") as router, pytest.raises(UnsupportedParameterError, match="effort"):
        router.reattach_research("job-1", "q", provider="fake", effort="high")
    assert router.get_research_provider("fake").polls == 0
