"""What the HTTP policy hook takes out of a response when its service answers ``filter``."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from tests.http_hook_helpers import BAD, DROP_BAD, URL, hooked_router, policy_service, two_results
from web_router import PolicyError
from web_router.exceptions_policy import PolicyUnavailableError
from web_router.hooks import policy_call
from web_router.hooks_http import HttpHook
from web_router.types import BrowseResponse, BrowseStep

__all__ = ["two_results"]
pytestmark = pytest.mark.usefixtures("two_results")


def _after(response: dict[str, Any]) -> dict[str, Any] | None:
    return asyncio.run(HttpHook(URL).after_call(policy_call("browse", {"task": "t"}), response))


@pytest.mark.parametrize("drop", [None, BAD, [BAD, 1]], ids=["missing", "not-a-list", "not-all-text"])
def test_a_filter_without_a_url_list_fails_closed(monkeypatch: pytest.MonkeyPatch, drop: Any) -> None:
    policy_service(monkeypatch, after={"decision": "filter", "drop_urls": drop})
    with hooked_router() as router, pytest.raises(PolicyUnavailableError, match="cannot read"):
        router.search("who won")


def test_filter_drops_the_listed_urls_and_the_raw_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    policy_service(monkeypatch, after=DROP_BAD)
    with hooked_router() as router:
        response = router.search("who won")
    assert [result.url for result in response.results] == ["https://example.com/0"]
    assert response.raw is None


def test_filter_drops_a_browse_step_on_a_listed_page(monkeypatch: pytest.MonkeyPatch) -> None:
    steps = [BrowseStep(url="https://ok.test/a"), BrowseStep(url=BAD, detail="secret")]
    response = BrowseResponse(provider="third", task="t", steps=steps)
    server = policy_service(monkeypatch, after=DROP_BAD)
    kept = _after(response.model_dump())
    assert server.body()["result_urls"] == ["https://ok.test/a", BAD]
    assert kept is not None and [step["url"] for step in kept["steps"]] == ["https://ok.test/a"]


def test_filter_reaches_nested_entries_and_lowers_the_count_shown(monkeypatch: pytest.MonkeyPatch) -> None:
    policy_service(monkeypatch, after=DROP_BAD)
    kept = _after(
        {
            "record_count": 3,
            "records": None,
            "result_count": 9,
            "results": [{"url": BAD}, {"url": "https://ok.test", "more": {"rows": [{"url": BAD}]}}],
        }
    )
    left = [{"url": "https://ok.test", "more": {"rows": []}}]
    assert kept == {"record_count": 3, "records": None, "result_count": 8, "results": left}


@pytest.mark.parametrize(
    ("count", "name"), [("document_count", "documents"), ("step_count", "steps"), ("record_count", "records")]
)
def test_each_list_has_its_own_count(monkeypatch: pytest.MonkeyPatch, count: str, name: str) -> None:
    policy_service(monkeypatch, after=DROP_BAD)
    assert _after({count: 2, name: [{"url": BAD}, {"url": None}]}) == {
        count: 1,
        name: [{"url": None}],
    }


def test_a_dropped_url_with_half_a_surrogate_is_still_dropped(monkeypatch: pytest.MonkeyPatch) -> None:
    policy_service(monkeypatch, after={"decision": "filter", "drop_urls": ["https://bad.test/?"]})
    assert _after({"results": [{"url": "https://bad.test/\ud83d"}]}) == {"results": []}


def test_dropping_a_page_that_is_no_list_entry_refuses_the_response(monkeypatch: pytest.MonkeyPatch) -> None:
    policy_service(monkeypatch, after=DROP_BAD)
    with pytest.raises(PolicyError, match="cannot be taken out"):
        _after({"url": BAD, "title": "the page a browser is on"})


def test_a_dropped_url_that_matches_nothing_is_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    policy_service(monkeypatch, after={"decision": "filter", "drop_urls": ["https://elsewhere.test"]})
    assert _after({"results": [{"url": BAD}]}) is None
    assert "ignored 1 URL" in caplog.text
