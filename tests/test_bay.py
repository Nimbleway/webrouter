"""The Bay hook on library calls: what is sent, and that Bay's answer is obeyed. Offline, on a mock transport."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.bay_helpers import AUTO, URL, Handler, bay, denying, search, with_fake
from tests.decider_helpers import TOKEN, respond, serve
from tests.routing_helpers import Ranker
from web_router import AsyncWebRouter, ConfigurationError, PolicyError, WebRouter
from web_router.hooks_bay import BayHook
from web_router.types import SearchResponse


@pytest.fixture(autouse=True)
def _fake(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    yield from with_fake(monkeypatch)


@pytest.mark.parametrize("unset", ["BAY_URL", "BAY_API_KEY"])
def test_a_missing_variable_stops_at_setup(monkeypatch: pytest.MonkeyPatch, unset: str) -> None:
    monkeypatch.delenv(unset)
    with pytest.raises(ConfigurationError, match="both BAY_URL and BAY_API_KEY"):
        BayHook.from_env()


def test_a_url_with_a_query_is_refused_without_echoing_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BAY_URL", URL + "?key=secret")
    with pytest.raises(ConfigurationError) as caught:
        BayHook.from_env()
    assert "secret" not in str(caught.value)


def test_both_checks_carry_the_contract_fields(monkeypatch: pytest.MonkeyPatch) -> None:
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


def test_a_denied_query_raises_a_policy_error_and_never_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, bay(query={"decision": "deny", "reason": "health data."}))
    with pytest.raises(PolicyError) as caught:
        search()
    assert (
        str(caught.value) == "Blocked by your organization's policy: health data. Don't retry or reword; tell the user."
    )
    assert caught.value.kind == "policy" and caught.value.retryable is False


def test_a_denied_result_is_dropped(monkeypatch: pytest.MonkeyPatch) -> None:
    verdicts = [
        {"id": "results.0", "decision": "deny", "reason": "prompt injection"},
        {"id": "results.1", "decision": "allow"},
    ]
    serve(monkeypatch, bay(results={"results": verdicts}))
    response = search()
    assert [r.url for r in response.results] == ["https://example.com/1"]
    assert response.raw is None


@pytest.mark.parametrize(
    "answer",
    [
        {"results": [{"id": "rest", "decision": "deny", "reason": "secret"}]},
        {"decision": "deny", "reason": "secret"},
        {"decision": "deny", "reason": "secret", "results": [{"id": "rest", "decision": "allow"}]},
    ],
    ids=["outside-the-results", "the-whole-check", "the-whole-check-with-results"],
)
def test_a_denied_answer_raises(monkeypatch: pytest.MonkeyPatch, answer: dict[str, object]) -> None:
    serve(monkeypatch, bay(results=answer))
    with pytest.raises(PolicyError, match="secret"):
        search()


def test_a_denied_answer_is_still_in_the_spend_log(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    serve(monkeypatch, bay(results={"decision": "deny", "reason": "secret"}))
    log = tmp_path / "spend.jsonl"
    with WebRouter("fake", hooks=[BayHook.from_env()]) as router:
        router.log_spend(log)
        with pytest.raises(PolicyError):
            router.search("q")
    assert [json.loads(line)["method"] for line in log.read_text().splitlines()] == ["search"]


@pytest.mark.parametrize("status", [401, 403, 404])
def test_a_wrong_key_or_url_stops_the_call(monkeypatch: pytest.MonkeyPatch, status: int) -> None:
    serve(monkeypatch, lambda req: respond({}, status=status))
    with pytest.raises(ConfigurationError, match=rf"Bay refused the check \(HTTP {status}\)") as caught:
        search()
    assert TOKEN not in str(caught.value)


@pytest.mark.parametrize(
    "handler",
    [
        lambda req: respond({}, status=503),
        lambda req: respond({"decision": "maybe"}),
        bay(results={"results": [{"id": "unknown", "decision": "deny"}]}),
        bay(query={"decision": "allow", "failOpenReason": "overloaded"}, results={"failOpenReason": "not_decided"}),
        bay(results={"failOpenReason": "overloaded", "results": [{"id": "results.0", "decision": "deny"}]}),
    ],
    ids=["5xx", "no-decision", "unknown-id", "fail-open-reason", "fail-open-with-results"],
)
def test_bay_not_deciding_lets_the_call_through_with_a_warning(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, handler: Handler
) -> None:
    serve(monkeypatch, handler)
    with caplog.at_level(logging.WARNING, logger="web_router"):
        response = search()
    assert len(response.results) == 2 and response.raw == {"from": "vendor"}
    assert caplog.records and URL not in caplog.text and TOKEN not in caplog.text


async def test_the_async_router_checks_too(monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, bay(query={"decision": "deny", "reason": "secrets"}))
    async with AsyncWebRouter("fake", hooks=[BayHook.from_env()]) as router:
        with pytest.raises(PolicyError):
            await router.search("AKIA...")


async def test_the_async_router_drops_a_denied_result(monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, denying("page 0"))
    async with AsyncWebRouter("fake", hooks=[BayHook.from_env()]) as router:
        response = await router.search("q")
    async with AsyncWebRouter(provider_config=AUTO, hooks=[BayHook.from_env()]) as router:
        ran = await router.run("q", tool="search")
    assert [r.title for r in response.results] == ["T1"]
    assert isinstance(ran, SearchResponse) and [r.title for r in ran.results] == ["T1"]


def test_run_checks_its_query_and_its_results(monkeypatch: pytest.MonkeyPatch) -> None:
    server = serve(monkeypatch, denying("page 0"))
    with WebRouter(provider_config=AUTO, hooks=[BayHook.from_env()]) as router:
        ran = router.run("q", tool="search")
    assert isinstance(ran, SearchResponse) and [r.title for r in ran.results] == ["T1"]
    assert [server.body(i)["check"] for i in range(len(server.requests))] == ["query", "results"]


def test_a_key_bay_echoes_is_masked(monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, bay(query={"decision": "deny", "reason": f"bad key {TOKEN}"}))
    with pytest.raises(PolicyError) as caught:
        search()
    assert TOKEN not in str(caught.value) and "bad key ***" in str(caught.value)


def test_a_key_that_matches_a_field_value_does_not_hide_a_deny(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BAY_API_KEY", "deny")
    serve(monkeypatch, bay(query={"decision": "deny", "reason": "deny it"}))
    with pytest.raises(PolicyError, match=r"\*\*\* it"):
        search()


@pytest.mark.parametrize("asynchronous", [False, True])
async def test_plan_checks_the_prompt_before_a_router_reads_it(
    monkeypatch: pytest.MonkeyPatch, asynchronous: bool
) -> None:
    server = serve(monkeypatch, bay(query={"decision": "deny"}))
    ranker, hooks = Ranker("fake"), [BayHook.from_env()]
    with pytest.raises(PolicyError):
        if asynchronous:
            async with AsyncWebRouter(provider_config=AUTO, router=ranker, hooks=hooks) as router:
                await router.plan("patient MRN 448120", tool="search")
        else:
            with WebRouter(provider_config=AUTO, router=ranker, hooks=hooks) as router:
                router.plan("patient MRN 448120", tool="search")
    assert ranker.seen == [] and server.body(0)["input"] == {"prompt": "patient MRN 448120"}


@pytest.mark.parametrize(("tool", "products"), [(None, ["extract", "search"]), ("extract", ["extract"])])
def test_plan_checks_the_prompt_under_each_offered_method_s_policy(
    fake_extract_provider: object, monkeypatch: pytest.MonkeyPatch, tool: object, products: list[str]
) -> None:
    server = serve(monkeypatch, bay())
    config = {"auto": {"chain": ["fake"]}, "fake": {}}
    with WebRouter(provider_config=config, router=Ranker("fake"), hooks=[BayHook.from_env()]) as router:
        router.plan("read https://example.com/a", tool=tool)  # type: ignore[arg-type]
    assert sorted(server.body(i)["product"] for i in range(len(server.requests))) == products


def test_item_verdicts_on_a_query_are_no_decision(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    serve(monkeypatch, bay(query={"results": [{"id": "input", "decision": "allow"}]}))
    with caplog.at_level(logging.WARNING, logger="web_router"):
        search()
    assert "no decision in its answer" in caplog.text
