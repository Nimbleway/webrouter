"""What the Bay hook sends for a response's items, and how a denied item leaves it. Offline, on a mock transport."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from tests.bay_helpers import bay, check, denying, with_fake
from tests.decider_helpers import respond, serve
from web_router import WebRouter
from web_router.hooks_bay import BayHook


@pytest.fixture(autouse=True)
def _fake(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    yield from with_fake(monkeypatch)


@pytest.mark.parametrize("at", [0, 15_990])
def test_a_long_text_is_checked_wherever_the_secret_sits(monkeypatch: pytest.MonkeyPatch, at: int) -> None:
    server = serve(monkeypatch, denying("AKIAIOSFODNN7EXAMPLE"))
    content = "x" * at + "AKIAIOSFODNN7EXAMPLE" + "x" * 100
    clean = {"url": "https://b", "content": "fine"}
    checked = check({"documents": [{"url": "https://a", "content": content}, clean]})
    assert checked is not None and checked["documents"] == [clean]
    assert all(len(r["content"]) <= 16_000 for r in server.body(0)["results"])


@pytest.mark.parametrize(
    "item",
    [{"extra": {"note": "סוד"}}, {"published_date": "סוד"}, {"warnings": ["סוד"]}],
    ids=["extra", "published-date", "warnings"],
)
def test_an_item_s_other_fields_are_checked_too(monkeypatch: pytest.MonkeyPatch, item: dict[str, Any]) -> None:
    serve(monkeypatch, denying("סוד"))
    checked = check({"documents": [{"url": "https://a", "content": "fine", **item}]})
    assert checked is not None and checked["documents"] == []


def test_a_dropped_page_is_logged_and_joins_the_failures(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    serve(monkeypatch, bay(results={"results": [{"id": "documents.0", "decision": "deny", "reason": "injection"}]}))
    checked = check({"documents": [{"url": "https://a", "content": "bad"}]})
    assert checked is not None and [(f["url"], f["error"], f["kind"]) for f in checked["failures"]] == [
        ("https://a", "Removed by your organization's policy: injection", "policy")
    ]
    assert "Bay's policy removed documents.0: injection" in caplog.text


def test_a_long_title_is_not_repeated_in_every_piece(monkeypatch: pytest.MonkeyPatch) -> None:
    server = serve(monkeypatch, denying("SECRET"))
    page = {"url": "https://a", "title": "t" * 50_000 + "SECRET", "content": "c" * 50_000}
    checked = check({"documents": [page]})
    assert checked is not None and checked["documents"] == []
    assert len(server.requests[0].content) < 110_000


def test_results_too_big_for_bay_are_sent_in_halves(monkeypatch: pytest.MonkeyPatch) -> None:
    def small(req: httpx.Request) -> httpx.Response:
        sent = json.loads(req.content)["results"]
        return respond({}, status=413) if len(sent) > 1 else denying("bad")(req)

    serve(monkeypatch, small)
    good = [{"content": "a"}, {"content": "b"}]
    assert check({"results": [*good, {"content": "bad"}]}) == {"results": good}


def test_text_json_cannot_hold_is_still_checked(monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, denying("secret"))
    assert check({"results": [{"content": "half an emoji \ud83d secret", "extra": {"at": object()}}]}) == {
        "results": []
    }
    with WebRouter("fake", hooks=[BayHook.from_env()]) as router:
        assert len(router.search("q", provider_options={"at": object()}).results) == 2


def test_a_deny_for_an_item_stands_after_a_later_allow_for_it(monkeypatch: pytest.MonkeyPatch) -> None:
    verdicts = [{"id": "results.0", "decision": "deny"}, {"id": "results.0", "decision": "allow"}]
    serve(monkeypatch, lambda req: respond({"results": [*verdicts, {"id": "results.1", "decision": "allow"}]}))
    assert check({"results": [{"content": "a"}, {"content": "b"}]}) == {"results": [{"content": "b"}]}


@pytest.mark.parametrize("fail_open", [False, True])
def test_a_decided_deny_stands_after_an_undecided_one(monkeypatch: pytest.MonkeyPatch, fail_open: bool) -> None:
    undecided = {"id": "results.0", "decision": "deny", "failOpenReason": ""}
    verdicts = [undecided, {"id": "results.0", "decision": "deny"}, {"id": "results.1", "decision": "allow"}]
    serve(monkeypatch, lambda req: respond({"results": verdicts}))
    assert check({"results": [{"content": "a"}, {"content": "b"}]}, fail_open=fail_open) == {
        "results": [{"content": "b"}]
    }


def test_a_result_that_is_only_a_number_is_checked(monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, denying("4111111111111111"))
    assert check({"results": [4111111111111111, "fine"]}) == {"results": ["fine"]}
