"""What each job backend declares about reattaching, and the refusals that follow from it."""

from __future__ import annotations

from importlib import import_module
from typing import Any

import pytest

from web_router import InvalidParameterError, ReattachUnsupportedError, UnsupportedParameterError, WebRouter
from web_router.providers.auto import AutoBrowseProvider, AutoResearchProvider
from web_router.registry import _BUILTIN_BROWSE_PROVIDERS, _BUILTIN_RESEARCH_PROVIDERS
from web_router.types import BrowseRequest, ResearchRequest


def _classes() -> list[Any]:
    table = [*_BUILTIN_RESEARCH_PROVIDERS.values(), *_BUILTIN_BROWSE_PROVIDERS.values()]
    return [getattr(import_module(module), name) for module, name, _extra in table]


@pytest.mark.parametrize("cls", _classes(), ids=lambda cls: f"{cls.__module__}.{cls.__name__}")
def test_every_registered_job_backend_declares_a_known_way_back(cls: Any) -> None:
    assert cls.reattachment() <= {"lookup", "idempotent_submit"}
    if cls in (AutoResearchProvider, AutoBrowseProvider):
        assert cls.reattachment() == frozenset()  # its handles live in the router that started them
    else:
        assert ("lookup" in cls.reattachment()) == cls.resumable


def test_the_default_follows_resumable_and_a_declaration_overrides_it(fake_research_provider: Any) -> None:
    assert fake_research_provider.reattachment() == {"lookup"}
    fake_research_provider.resumable = False
    try:
        assert fake_research_provider.reattachment() == frozenset()
        fake_research_provider.reattach_support = frozenset({"idempotent_submit"})
        assert fake_research_provider.reattachment() == {"idempotent_submit"}
    finally:
        fake_research_provider.resumable = True
        fake_research_provider.reattach_support = None


def test_idempotent_submit_alone_is_not_enough_to_reattach_by_id(fake_research_provider: Any) -> None:
    fake_research_provider.reattach_support = frozenset({"idempotent_submit"})
    try:
        with WebRouter("fake") as router, pytest.raises(ReattachUnsupportedError):
            router.reattach_research("job-1", "q", provider="fake")
    finally:
        fake_research_provider.reattach_support = None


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
