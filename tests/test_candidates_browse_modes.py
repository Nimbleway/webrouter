"""A router's ``extra_modes`` for browse: a browse agent's model offered as a vendor mode of its backend."""

from __future__ import annotations

import pytest

from web_router import WebRouter
from web_router.providers._attempt_step import in_mode
from web_router.providers._pinning import in_its_mode
from web_router.providers.auto import AutoBrowseProvider
from web_router.providers.base import BrowseJob
from web_router.registry import get_browse_provider_class
from web_router.routing.attempts import Attempt
from web_router.routing.candidates import build_candidates
from web_router.routing.pricing import attempt_cost, measured_costs
from web_router.types import BrowseRequest, BrowseResponse
from web_router.types_browse import BrowseProgress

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


def test_a_browse_attempt_in_a_mode_runs_in_that_mode() -> None:
    member = get_browse_provider_class("browser-use")()
    assert in_mode(member, BROWSE["browse"], MODE).mode == MODE
    assert in_mode(member, BROWSE["browse"], None).mode is None


def test_a_browse_attempt_in_a_mode_is_priced_at_that_mode() -> None:
    moded = in_mode(get_browse_provider_class("browser-use")(), BROWSE["browse"], MODE)
    with measured_costs({("browse", "browser-use", MODE): 0.4, ("browse", "browser-use", None): 0.1}):
        assert attempt_cost(Attempt(tool="browse", provider="browser-use", request=moded)) == 0.4


def test_a_browse_mode_that_writes_a_field_the_caller_set_is_refused_when_offered() -> None:
    asked = {"browse": BROWSE["browse"].model_copy(update={"provider_options": {"llm": "gpt-4.1"}})}
    found = build_candidates(WebRouter(), asked, extra_modes={"browser-use": [MODE]})
    assert [c.id for c in found.candidates if c.provider == "browser-use"] == ["browse:browser-use"]
    assert any(MODE in str(dropped) and "llm" in str(dropped) for dropped in found.dropped.items())


class _Finished:
    """A member's browse job submitted in ``request``'s mode."""

    provider = "browser-use"

    def __init__(self, request: BrowseRequest) -> None:
        self._request = request


def test_a_finished_browse_in_a_mode_is_priced_at_that_mode() -> None:
    moded = in_mode(get_browse_provider_class("browser-use")(), BROWSE["browse"], MODE)
    answer = BrowseResponse(provider="browser-use", task="t")
    priced = in_its_mode(
        _Finished(moded), {("browse", "browser-use", MODE): 0.4, ("browse", "browser-use", None): 0.1}, answer
    )
    assert (priced.cost_usd, priced.cost_source) == (0.4, "estimated")


def test_the_auto_browse_chain_meters_each_task_it_starts() -> None:
    job = BrowseJob(
        get_browse_provider_class("browser-use")(), BROWSE["browse"], BrowseProgress(job_id="j", state="running")
    )
    AutoBrowseProvider()._took("browser-use", job)
    assert job.stamp is not None


def test_the_auto_browse_chain_prices_a_task_at_its_starts_costs_wherever_it_is_polled() -> None:
    moded = in_mode(get_browse_provider_class("browser-use")(), BROWSE["browse"], MODE)
    job = BrowseJob(get_browse_provider_class("browser-use")(), moded, BrowseProgress(job_id="j", state="running"))
    with measured_costs({("browse", "browser-use", MODE): 0.4}):
        AutoBrowseProvider()._took("browser-use", job)
    assert job.stamp is not None
    priced = job.stamp(BrowseResponse(provider="browser-use", task="t"))  # polled later, with no costs in force
    assert (priced.cost_usd, priced.cost_source) == (0.4, "estimated")


def test_a_finished_browse_in_an_unpriced_mode_states_its_cost_unknown() -> None:
    moded = in_mode(get_browse_provider_class("browser-use")(), BROWSE["browse"], MODE)
    answer = BrowseResponse(provider="browser-use", task="t")
    priced = in_its_mode(_Finished(moded), {("browse", "browser-use", None): 0.1}, answer)
    assert priced.cost_usd is None and "cost_usd" in priced.model_fields_set, "not left for the default row's price"
