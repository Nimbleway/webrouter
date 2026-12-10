"""Bay policy checks on library calls: what is sent, and that Bay's answer is obeyed. Offline, on a mock transport."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from tests.conftest import FakeProvider
from tests.decider_helpers import TOKEN, bay, bay_on, respond, serve
from tests.routing_helpers import Ranker
from web_router import AsyncWebRouter, BayPolicyError, ConfigurationError, WebRouter
from web_router.bay import acheck_data, bay_from_env
from web_router.providers._deadline import call_deadline
from web_router.registry import register_provider, unregister_provider
from web_router.routing._runner import _on_private_loop
from web_router.types import SearchRequest, SearchResponse, SearchResult

URL = "https://bay.test/api/enforce/hooks/nimble/v1"
Handler = Callable[[httpx.Request], httpx.Response]
AUTO = {"auto": {"chain": ["fake"]}}


class TwoResults(FakeProvider):
    def _respond(self, request: SearchRequest) -> SearchResponse:
        results = [SearchResult(url=f"https://example.com/{i}", title=f"T{i}", content=f"page {i}") for i in (0, 1)]
        return SearchResponse(provider=self.name, query=request.query, results=results, raw={"from": "vendor"})


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> Any:
    bay_on(monkeypatch, URL)
    register_provider("fake", TwoResults)
    yield TwoResults
    unregister_provider("fake")


def search(query: str = "patient MRN 448120") -> SearchResponse:
    with WebRouter("fake") as router:
        return router.search(query)


def test_no_bay_variables_sends_nothing(fake: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BAY_URL")
    monkeypatch.delenv("BAY_API_KEY")
    server = serve(monkeypatch, bay())
    response = search()
    assert server.requests == []
    assert response.raw == {"from": "vendor"} and len(response.results) == 2


@pytest.mark.parametrize("unset", ["BAY_URL", "BAY_API_KEY"])
def test_one_variable_without_the_other_stops_at_setup(fake: Any, monkeypatch: pytest.MonkeyPatch, unset: str) -> None:
    monkeypatch.delenv(unset)
    with pytest.raises(ConfigurationError, match="both BAY_URL and BAY_API_KEY"):
        WebRouter("fake")


def test_a_url_with_a_query_is_refused_without_echoing_it(fake: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BAY_URL", URL + "?key=secret")
    with pytest.raises(ConfigurationError) as caught:
        WebRouter("fake")
    assert "secret" not in str(caught.value)


def test_both_checks_carry_the_contract_fields(fake: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    server = serve(monkeypatch, bay())
    search()
    query, results = server.body(0), server.body(1)
    assert server.requests[0].headers["Authorization"] == f"Bearer {TOKEN}"
    assert str(server.requests[0].url) == URL
    assert query["check"] == "query" and query["input"]["query"] == "patient MRN 448120"
    assert query["product"] == "search" and query["caller"] == {"client": "webrouter"}
    assert results["check"] == "results" and results["requestId"] == query["requestId"]
    assert "sessionId" not in query
    sent = {r["id"]: r for r in results["results"]}
    assert sent["results.0"]["url"] == "https://example.com/0" and sent["results.0"]["title"] == "T0"
    assert sent["results.0"]["content"].startswith("page 0")
    assert set(sent) == {"results.0", "results.1", "rest"} and "vendor" not in json.dumps(sent)


def test_a_denied_query_raises_a_policy_error_and_never_runs(fake: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, bay(query={"decision": "deny", "reason": "health data."}))
    with WebRouter("fake") as router, pytest.raises(BayPolicyError) as caught:
        router.search("patient MRN 448120")
    assert str(caught.value) == (
        "Blocked by your organization's Bay policy: health data. Don't retry or reword; tell the user."
    )
    assert caught.value.kind == "policy" and caught.value.retryable is False


def test_a_denied_result_is_dropped(fake: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    verdicts = [
        {"id": "results.0", "decision": "deny", "reason": "prompt injection"},
        {"id": "results.1", "decision": "allow"},
    ]
    serve(monkeypatch, bay(results={"results": verdicts}))
    response = search()
    assert [r.url for r in response.results] == ["https://example.com/1"]
    assert response.raw is None


def denying(text: str) -> Handler:
    """A Bay that denies each result ``text`` is in."""

    def handler(req: httpx.Request) -> httpx.Response:
        sent = json.loads(req.content).get("results", [])
        return respond({"results": [{"id": r["id"], "decision": "deny" if text in str(r) else "allow"} for r in sent]})

    return handler


def check(data: dict[str, Any]) -> dict[str, Any] | None:
    bay = bay_from_env({"client": "t"})
    assert bay is not None
    return asyncio.run(acheck_data(bay, "extract", "r1", data))


@pytest.mark.parametrize("at", [0, 15_990, 31_490, 50_000])
def test_a_long_text_is_checked_wherever_the_secret_sits(fake: Any, monkeypatch: pytest.MonkeyPatch, at: int) -> None:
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
def test_an_item_s_other_fields_are_checked_too(
    fake: Any, monkeypatch: pytest.MonkeyPatch, item: dict[str, Any]
) -> None:
    serve(monkeypatch, denying("סוד"))
    checked = check({"documents": [{"url": "https://a", "content": "fine", **item}]})
    assert checked is not None and checked["documents"] == []


def test_a_dropped_page_is_logged_and_joins_the_failures(
    fake: Any, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    serve(monkeypatch, bay(results={"results": [{"id": "documents.0", "decision": "deny", "reason": "injection"}]}))
    checked = check({"documents": [{"url": "https://a", "content": "bad"}]})
    assert checked is not None and [(f["url"], f["error"]) for f in checked["failures"]] == [
        ("https://a", "Removed by your organization's Bay policy: injection")
    ]
    assert "Bay's policy removed documents.0: injection" in caplog.text


def test_a_long_title_is_not_repeated_in_every_piece(fake: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    server = serve(monkeypatch, denying("SECRET"))
    page = {"url": "https://a", "title": "t" * 50_000 + "SECRET", "content": "c" * 50_000}
    checked = check({"documents": [page]})
    assert checked is not None and checked["documents"] == []
    assert len(server.requests[0].content) < 110_000


def test_results_too_big_for_bay_are_sent_in_halves(fake: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    def small(req: httpx.Request) -> httpx.Response:
        sent = json.loads(req.content)["results"]
        return respond({}, status=413) if len(sent) > 1 else denying("bad")(req)

    serve(monkeypatch, small)
    good = [{"content": "a"}, {"content": "b"}]
    assert check({"results": [*good, {"content": "bad"}]}) == {"results": good}


@pytest.mark.parametrize(
    "answer",
    [
        {"results": [{"id": "rest", "decision": "deny", "reason": "secret"}]},
        {"decision": "deny", "reason": "secret"},
        {"decision": "deny", "reason": "secret", "results": [{"id": "rest", "decision": "allow"}]},
    ],
    ids=["outside-the-results", "the-whole-check", "the-whole-check-with-results"],
)
def test_a_denied_answer_raises(fake: Any, monkeypatch: pytest.MonkeyPatch, answer: dict[str, Any]) -> None:
    serve(monkeypatch, bay(results=answer))
    with pytest.raises(BayPolicyError, match="secret"):
        search()


def test_a_denied_answer_is_still_in_the_spend_log(fake: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    serve(monkeypatch, bay(results={"decision": "deny", "reason": "secret"}))
    log = tmp_path / "spend.jsonl"
    with WebRouter("fake") as router:
        router.log_spend(log)
        with pytest.raises(BayPolicyError):
            router.search("q")
    assert [json.loads(line)["method"] for line in log.read_text().splitlines()] == ["search"]


@pytest.mark.parametrize("status", [401, 403, 404])
def test_a_wrong_key_or_url_stops_the_call(fake: Any, monkeypatch: pytest.MonkeyPatch, status: int) -> None:
    serve(monkeypatch, lambda req: respond({}, status=status))
    with pytest.raises(ConfigurationError, match=rf"Bay refused the check \(HTTP {status}\)") as caught:
        search()
    assert TOKEN not in str(caught.value)


def _timeout(req: httpx.Request) -> httpx.Response:
    raise httpx.ReadTimeout("slow", request=req)


@pytest.mark.parametrize(
    "handler",
    [
        _timeout,
        lambda req: respond({}, status=503),
        lambda req: respond({}, status=400),
        lambda req: respond({"decision": "maybe"}),
        bay(results={"results": [{"id": "unknown", "decision": "deny"}]}),
        bay(query={"decision": "allow", "failOpenReason": "overloaded"}, results={"failOpenReason": "not_decided"}),
        bay(results={"failOpenReason": "overloaded", "results": [{"id": "results.0", "decision": "deny"}]}),
    ],
    ids=["timeout", "5xx", "400", "no-decision", "unknown-id", "fail-open-reason", "fail-open-with-results"],
)
def test_bay_not_deciding_lets_the_call_through_with_a_warning(
    fake: Any, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, handler: Handler
) -> None:
    serve(monkeypatch, handler)
    with caplog.at_level(logging.WARNING, logger="web_router.bay"):
        response = search()
    assert len(response.results) == 2 and response.raw == {"from": "vendor"}
    assert caplog.records and URL not in caplog.text and TOKEN not in caplog.text


def test_a_short_time_limit_does_not_cut_the_checks(fake: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    server = serve(monkeypatch, bay())
    with call_deadline(0.5):
        search()
    assert [r.extensions["timeout"]["read"] for r in server.requests] == [2.0, 2.0]


async def test_the_async_router_checks_too(fake: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, bay(query={"decision": "deny", "reason": "secrets"}))
    async with AsyncWebRouter("fake") as router:
        with pytest.raises(BayPolicyError):
            await router.search("AKIA...")


async def test_the_async_router_drops_a_denied_result(fake: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, denying("page 0"))
    async with AsyncWebRouter("fake") as router:
        response = await router.search("q")
    async with AsyncWebRouter(provider_config=AUTO) as router:
        ran = await router.run("q", tool="search")
    assert [r.title for r in response.results] == ["T1"]
    assert isinstance(ran, SearchResponse) and [r.title for r in ran.results] == ["T1"]


def test_run_checks_its_query_and_its_results(fake: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    server = serve(monkeypatch, denying("page 0"))
    with WebRouter(provider_config=AUTO) as router:
        ran = router.run("q", tool="search")
    assert isinstance(ran, SearchResponse) and [r.title for r in ran.results] == ["T1"]
    assert [server.body(i)["check"] for i in range(len(server.requests))] == ["query", "results"]


def test_text_json_cannot_hold_is_still_checked(fake: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, denying("secret"))
    assert check({"results": [{"content": "half an emoji \ud83d secret", "extra": {"at": object()}}]}) == {
        "results": []
    }
    with WebRouter("fake") as router:
        assert len(router.search("q", provider_options={"at": object()}).results) == 2


def test_a_key_bay_echoes_is_masked(fake: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, bay(query={"decision": "deny", "reason": f"bad key {TOKEN}"}))
    with pytest.raises(BayPolicyError) as caught:
        search()
    assert TOKEN not in str(caught.value) and "bad key ***" in str(caught.value)


def test_a_key_that_matches_a_field_value_does_not_hide_a_deny(fake: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BAY_API_KEY", "deny")
    serve(monkeypatch, bay(query={"decision": "deny", "reason": "deny it"}))
    with pytest.raises(BayPolicyError, match=r"\*\*\* it"):
        search()


def test_the_query_check_sees_the_options_a_router_set(fake: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    server = serve(monkeypatch, bay())
    prepared = WebRouter._prepared

    def routed(self: Any, *args: Any) -> Any:
        route, request, record = prepared(self, *args)
        return route, request.model_copy(update={"query": "set by the router"}), record

    monkeypatch.setattr(WebRouter, "_prepared", routed)
    search()
    assert [server.body(i)["input"]["query"] for i in range(2)] == ["patient MRN 448120", "set by the router"]


@pytest.mark.parametrize("asynchronous", [False, True])
async def test_plan_checks_the_prompt_before_a_router_reads_it(
    fake: Any, monkeypatch: pytest.MonkeyPatch, asynchronous: bool
) -> None:
    server = serve(monkeypatch, bay(query={"decision": "deny"}))
    ranker = Ranker("fake")
    with pytest.raises(BayPolicyError):
        if asynchronous:
            async with AsyncWebRouter(provider_config=AUTO, router=ranker) as router:
                await router.plan("patient MRN 448120", tool="search")
        else:
            with WebRouter(provider_config=AUTO, router=ranker) as router:
                router.plan("patient MRN 448120", tool="search")
    assert ranker.seen == [] and server.body(0)["input"] == {"prompt": "patient MRN 448120"}


def test_a_query_too_big_for_bay_is_blocked(fake: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, lambda req: respond({}, status=413))
    with pytest.raises(BayPolicyError, match="too large for Bay to check"):
        search("x" * 100_000)


def test_item_verdicts_on_a_query_are_no_decision(
    fake: Any, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    serve(monkeypatch, bay(query={"results": [{"id": "input", "decision": "allow"}]}))
    with caplog.at_level(logging.WARNING, logger="web_router.bay"):
        search()
    assert "no decision in its answer" in caplog.text


def test_a_nan_option_is_checked_not_crashed_on(fake: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    server = serve(monkeypatch, bay())
    with WebRouter("fake") as router:
        router.search("q", provider_options={"ratio": float("nan")})
    assert server.body(0)["input"]["provider_options"] == {"ratio": "NaN"}


def test_resends_in_halves_share_one_timeout(fake: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    async def slow(req: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.2)
        sent = json.loads(req.content)["results"]
        return (
            respond({}, status=413)
            if len(sent) > 1
            else respond({"results": [{"id": sent[0]["id"], "decision": "deny"}]})
        )

    monkeypatch.setattr("web_router.bay.BAY_TIMEOUT_S", 0.5)
    serve(monkeypatch, slow)  # type: ignore[arg-type]
    assert check({"results": [{"content": "a"}, {"content": "b"}, {"content": "c"}]}) is None


@pytest.mark.parametrize(("tool", "products"), [(None, ["extract", "search"]), ("extract", ["extract"])])
def test_plan_checks_the_prompt_under_each_offered_method_s_policy(
    fake: Any, fake_extract_provider: Any, monkeypatch: pytest.MonkeyPatch, tool: Any, products: list[str]
) -> None:
    server = serve(monkeypatch, bay())
    with WebRouter(provider_config={"auto": {"chain": ["fake"]}, "fake": {}}, router=Ranker("fake")) as router:
        router.plan("read https://example.com/a", tool=tool)
    assert sorted(server.body(i)["product"] for i in range(len(server.requests))) == products


def test_a_check_stops_waiting_at_its_timeout(
    fake: Any, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def slow(req: httpx.Request) -> httpx.Response:
        await asyncio.sleep(5)
        return respond({"decision": "deny"})

    serve(monkeypatch, slow)  # type: ignore[arg-type]
    monkeypatch.setattr("web_router.bay.BAY_TIMEOUT_S", 0.01)
    response = search()
    assert len(response.results) == 2 and "no whole answer in time" in caplog.text


def test_a_sync_check_does_not_need_the_routers_shared_loop(fake: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, bay())

    async def inside() -> int:
        return len(search().results)

    assert _on_private_loop(inside()).result(timeout=5) == 2
