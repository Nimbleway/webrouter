"""The Diffbot research provider, over a stubbed search agent.

Verified against the live API on 2026-12-11: one streamed run of about 40
seconds, from which the events below are trimmed. The stream sent 91 ``data:``
events and ``: ping`` comments between them, the agent's working notes as
``reasoning_content`` deltas, the whole answer in one ``content`` delta, then a
``finish_reason`` of ``stop`` and no ``[DONE]`` line. The answer closed with a
numbered ``**Sources**`` list. A wrong token answered 401.

Not verified live: an ``error`` event mid-stream, and structured output, which
is why ``output_schema`` raises.
"""

from __future__ import annotations

import json
import os
from typing import Any

import httpx
import pytest

from web_router.exceptions import ProviderError, UnsupportedParameterError
from web_router.providers.diffbot_research import DiffbotResearchProvider
from web_router.types import ResearchRequest

RUN_ID = "chatcmpl-854346ffa21fa034a4273363"

ANSWER = (
    "**Mike Tung** is the founder and current CEO of Diffbot, founded in 2011.[1][2]\n\n"
    "**Sources**\n\n"
    "1. **[Diffbot](https://en.wikipedia.org/wiki/Diffbot)** · en.wikipedia.org  \n"
    "   founder and CEO Mike Tung\n"
    "2. **[Mike Tung - Founder & CEO at Diffbot](https://theorg.com/org/diffbot/org-chart/mike-tung)** · theorg.com"
)


def _event(finish_reason: str | None = None, **delta: Any) -> dict[str, Any]:
    return {
        "id": RUN_ID,
        "choices": [{"delta": {"content": None, "reasoning_content": None, **delta}, "finish_reason": finish_reason}],
        "created": 1797017009,
        "model": "diffbot-search-agent",
        "object": "chat.completion.chunk",
    }


EVENTS = [
    _event(content="", role="assistant"),
    _event(reasoning_content="Searching: Diffbot CEO founder founded\n\n"),
    _event(content=ANSWER),
    _event("stop"),
]


def _stream(events: list[dict[str, Any]]) -> str:
    return ": ping\n\n" + "".join(f"data: {json.dumps(event)}\n\n" for event in events)


def _provider(body: str, sent: list[httpx.Request] | None = None) -> DiffbotResearchProvider:
    def handle(request: httpx.Request) -> httpx.Response:
        if sent is not None:
            sent.append(request)
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})

    return DiffbotResearchProvider(api_key="test-token", transport=httpx.MockTransport(handle))


def test_a_run_is_one_streamed_chat_completion_to_the_search_agent() -> None:
    sent: list[httpx.Request] = []

    _provider(_stream(EVENTS), sent).research(ResearchRequest(query="Who runs Diffbot?"))

    (request,) = sent
    assert (request.method, request.url.host, request.url.path) == ("POST", "llm.diffbot.com", "/v1/chat/completions")
    assert request.headers["authorization"] == "Bearer test-token"
    assert json.loads(request.content) == {
        "model": "diffbot-search-agent",
        "messages": [{"role": "user", "content": "Who runs Diffbot?"}],
        "stream": True,
    }


def test_the_answer_is_the_streamed_content_and_its_source_list_becomes_citations() -> None:
    response = _provider(_stream(EVENTS)).research(ResearchRequest(query="q"))

    assert (response.provider, response.answer, response.outcome) == ("diffbot", ANSWER, "complete")
    assert response.request_id == RUN_ID and response.raw == EVENTS
    first, second = response.citations
    assert (first.url, first.title, first.field) == ("https://en.wikipedia.org/wiki/Diffbot", "Diffbot", "[1]")
    assert first.extra == {"note": "founder and CEO Mike Tung"}
    assert (second.url, second.field, second.extra) == (
        "https://theorg.com/org/diffbot/org-chart/mike-tung",
        "[2]",
        {},
    )


def test_a_caller_cannot_turn_the_stream_off() -> None:
    sent: list[httpx.Request] = []
    request = ResearchRequest(query="q", provider_options={"stream": False, "temperature": 0})

    assert _provider(_stream(EVENTS), sent).research(request).answer == ANSWER
    body = json.loads(sent[0].content)
    assert (body["stream"], body["temperature"]) == (True, 0)


def test_an_answer_cut_at_the_output_limit_is_partial() -> None:
    events = [_event(content="Mike Tung founded"), _event("length")]
    response = _provider(_stream(events)).research(ResearchRequest(query="q"))
    assert (response.answer, response.outcome) == ("Mike Tung founded", "partial")


def test_only_the_closing_source_list_is_cited() -> None:
    body = "Two companies:\n\n1. **[Acme](https://acme.example)** makes anvils.[1]\n\n"
    events = [_event(content=body + ANSWER), _event("stop")]
    response = _provider(_stream(events)).research(ResearchRequest(query="q"))
    assert [citation.field for citation in response.citations] == ["[1]", "[2]"]
    assert "https://acme.example" not in [citation.url for citation in response.citations]


def test_an_answer_with_no_source_list_has_no_citations() -> None:
    events = [_event(content="Paris."), _event("stop")]
    response = _provider(_stream(events)).research(ResearchRequest(query="q"))
    assert (response.answer, response.citations) == ("Paris.", [])


async def test_the_async_path_reads_the_same_stream() -> None:
    response = await _provider(_stream(EVENTS)).aresearch(ResearchRequest(query="q"))
    assert response.answer == ANSWER and len(response.citations) == 2


def test_a_submitted_run_is_already_complete_and_cannot_be_polled() -> None:
    provider = _provider(_stream(EVENTS))
    job = provider.submit(ResearchRequest(query="q"))

    assert job.result().answer == ANSWER
    with pytest.raises(ProviderError):
        provider.poll(ResearchRequest(query="q"), RUN_ID)


def test_a_stream_cut_before_its_finish_reason_is_an_error_not_a_short_answer() -> None:
    with pytest.raises(ProviderError, match="finish_reason"):
        _provider(_stream(EVENTS[:-1])).research(ResearchRequest(query="q"))


def test_an_error_event_raises_with_its_text() -> None:
    with pytest.raises(ProviderError, match="overloaded"):
        _provider(_stream([{"error": {"message": "overloaded"}}])).research(ResearchRequest(query="q"))


@pytest.mark.parametrize(
    "option",
    [{"effort": "low"}, {"output_schema": {"type": "object"}}, {"include_domains": ["a.com"]}],
)
def test_an_unmapped_option_raises_rather_than_being_dropped(option: dict[str, Any]) -> None:
    with pytest.raises(UnsupportedParameterError, match=next(iter(option))):
        _provider("").validate(ResearchRequest(query="q", **option))


@pytest.mark.integration
@pytest.mark.skipif(not os.getenv("DIFFBOT_API_TOKEN"), reason="DIFFBOT_API_TOKEN not set")
def test_live_research_answers_with_citations() -> None:
    from tests.conftest import billing_aware
    from web_router import WebRouter

    with WebRouter("diffbot") as router, billing_aware("diffbot"):
        response = router.research("Who founded Diffbot, and in what year? Cite your sources.")

    assert response.provider == "diffbot"
    assert response.answer
    assert response.citations
    assert all(citation.url.startswith("http") for citation in response.citations)
