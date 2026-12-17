"""Policy decisions apply to one dispatch, including a fallback."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Iterator

import pytest

from tests.conftest import FakeExtractProvider, FakeProvider
from web_router import AsyncWebRouter, Budget, ProviderError, WebRouter, registry
from web_router.policy import PolicyDeniedError, PolicyInput, PolicyUnavailableError
from web_router.types import ExtractFailure, ExtractRequest, ExtractResponse, SearchRequest, SearchResponse


@pytest.fixture
def events() -> Iterator[list[str]]:
    log: list[str] = []

    class Primary(FakeProvider):
        name = "primary"

        def _respond(self, request: SearchRequest) -> SearchResponse:
            log.append(self.name)
            raise ProviderError(self.name, "service unavailable")

    class Backup(Primary):
        name = "backup"

    class Last(Primary):
        name = "last"

    for member in (Primary, Backup, Last):
        registry.register_provider(member.name, member)
    try:
        yield log
    finally:
        for member in (Primary, Backup, Last):
            registry.unregister_provider(member.name)


CHAIN = {"auto": {"chain": ["primary", "backup", "last"]}}


def test_denied_fallback_stops_before_backup_or_later_dispatch(events: list[str]) -> None:
    def decide(candidate: PolicyInput) -> bool:
        assert candidate == PolicyInput("search", candidate.provider, query="weather")
        events.append(f"check {candidate.provider}")
        return candidate.provider != "backup"

    with WebRouter(policy=decide, provider_config=CHAIN) as router, pytest.raises(PolicyDeniedError):
        router.search("weather")
    assert events == ["check primary", "primary", "check backup"]


async def test_async_fallback_awaits_a_fresh_decision(events: list[str]) -> None:
    async def decide(candidate: PolicyInput) -> bool:
        events.append(f"check {candidate.provider}")
        return candidate.provider != "backup"

    async with AsyncWebRouter(policy=decide, provider_config=CHAIN) as router:
        with pytest.raises(PolicyDeniedError):
            await router.search("weather")
    assert events == ["check primary", "primary", "check backup"]


def test_policy_failure_cannot_trigger_fallback(events: list[str]) -> None:
    def unavailable(candidate: PolicyInput) -> bool:
        raise ProviderError("policy", "offline")

    with WebRouter(policy=unavailable, provider_config=CHAIN) as router, pytest.raises(PolicyUnavailableError) as error:
        router.search("weather")
    assert isinstance(error.value.__cause__, ProviderError)
    assert events == []


async def test_direct_extract_accepts_sync_hook_and_passes_only_urls_and_provider() -> None:
    urls = ["https://example.org/", "https://example.com/a"]
    seen: list[PolicyInput] = []

    def decide(candidate: PolicyInput) -> bool:
        seen.append(candidate)
        return False

    provider = FakeExtractProvider()
    async with AsyncWebRouter(policy=decide) as router:
        with pytest.raises(PolicyDeniedError):
            await router.extract(urls, provider=provider)
    assert seen == [PolicyInput("extract", "fake", urls=tuple(urls))]
    assert provider.calls == []


@pytest.mark.parametrize("invalid", [None, 1])
def test_invalid_decision_releases_direct_reservation(invalid: object) -> None:
    class Priced(FakeProvider):
        name = "tavily"

    provider = Priced()
    with WebRouter(policy=lambda _: invalid) as router, router.budget(Budget(max_cost_usd=1)) as pool:
        with pytest.raises(PolicyUnavailableError):
            router.search("weather", provider=provider)
        assert pool.status().remaining_usd == 1
    assert provider.requests == []


def test_parallel_extract_refuses_policy_before_racing(fake_extract_provider: type[FakeExtractProvider]) -> None:
    config = {"max": {"chain": ["fake"]}}
    with (
        WebRouter(policy=lambda _: True, provider_config=config) as router,
        pytest.raises(PolicyUnavailableError, match="max"),
    ):
        router.extract("https://example.com", provider="max")


@pytest.mark.parametrize("use_async", [False, True])
@pytest.mark.usefixtures("fake_extract_provider")
async def test_partial_extract_checks_only_retried_urls(use_async: bool) -> None:
    urls = ["https://example.com/ok", "https://example.com/retry"]
    seen: list[PolicyInput] = []

    class Partial(FakeExtractProvider):
        name = "partial"
        batches_urls = True

        def _respond(self, request: ExtractRequest, batch: list[str]) -> ExtractResponse:
            answer = super()._respond(request, batch[:1])
            return answer.model_copy(update={"failures": [ExtractFailure(url=batch[1], error="unavailable")]})

    def decide(candidate: PolicyInput) -> bool:
        seen.append(candidate)
        return candidate.provider == "partial"

    config = {"auto": {"chain": ["partial", "fake"]}}
    registry.register_extract_provider("partial", Partial)
    try:
        with pytest.raises(PolicyDeniedError):
            if use_async:
                async with AsyncWebRouter(policy=decide, provider_config=config) as client:
                    await client.extract(urls)
            else:
                with WebRouter(policy=decide, provider_config=config) as router:
                    await asyncio.to_thread(router.extract, urls)
    finally:
        registry.unregister_extract_provider("partial")
    assert seen == [
        PolicyInput("extract", "partial", urls=tuple(urls)),
        PolicyInput("extract", "fake", urls=(urls[1],)),
    ]


def test_sync_router_rejects_async_decision() -> None:
    async def allow() -> bool:
        return True

    provider = FakeProvider()
    reply = allow()
    with WebRouter(policy=lambda _: reply) as router, pytest.raises(PolicyUnavailableError):
        router.search("weather", provider=provider)
    assert inspect.getcoroutinestate(reply) == inspect.CORO_CLOSED
    assert provider.requests == []


def test_plan_execution_checks_the_candidate(events: list[str]) -> None:
    with WebRouter(policy=lambda _: False, provider_config=CHAIN) as router, pytest.raises(PolicyDeniedError):
        router.run("weather", tool="search")
    assert events == []


def test_direct_provider_named_auto_still_needs_approval() -> None:
    class Custom(FakeProvider):
        name = "auto"

    provider = Custom()
    with WebRouter(policy=lambda _: False) as router, pytest.raises(PolicyDeniedError):
        router.search("weather", provider=provider)
    assert provider.requests == []


@pytest.mark.parametrize("use_async", [False, True])
@pytest.mark.usefixtures("fake_extract_provider")
async def test_parser_needs_approval_before_the_web_chain(use_async: bool) -> None:
    config = {"auto": {"chain": ["fake"], "document_parser": "fake"}}
    urls = ["https://example.org/file.pdf", "https://example.org/page"]
    seen: list[PolicyInput] = []

    def deny(candidate: PolicyInput) -> bool:
        seen.append(candidate)
        return False

    with pytest.raises(PolicyDeniedError):
        if use_async:
            async with AsyncWebRouter(policy=deny, provider_config=config) as client:
                await client.extract(urls)
        else:
            with WebRouter(policy=deny, provider_config=config) as router:
                await asyncio.to_thread(router.extract, urls)
    assert seen == [PolicyInput("extract", "fake", urls=(urls[0],))]
