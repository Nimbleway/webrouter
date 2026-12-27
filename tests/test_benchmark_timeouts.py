"""A backend's own timeout and the comparison deadline are different failures."""

from __future__ import annotations

import asyncio
from unittest.mock import patch

import pytest

from tests.conftest import FakeExtractProvider, FakeProvider
from web_router import AsyncWebRouter, BenchmarkTimeoutError, WebRouter
from web_router.exceptions import ProviderError, ProviderNotFoundError
from web_router.types import ExtractRequest, ExtractResponse, SearchRequest, SearchResponse


class _TimedOut(FakeProvider):
    name = "timed-out"

    def search(self, request: SearchRequest) -> SearchResponse:
        raise TimeoutError("backend deadline")

    async def asearch(self, request: SearchRequest) -> SearchResponse:
        return self.search(request)


@pytest.mark.parametrize("timeout", [5.0, None])
async def test_a_provider_timeout_keeps_its_cause(timeout: float | None) -> None:
    with WebRouter() as router:
        sync = router.benchmark("q", providers=[_TimedOut(), FakeProvider()], timeout=timeout)
    async with AsyncWebRouter() as async_router:
        on_loop = await async_router.benchmark("q", providers=[_TimedOut(), FakeProvider()], timeout=timeout)

    for report in (sync, on_loop):
        error = report["timed-out"].error
        assert isinstance(error, ProviderError)
        assert isinstance(error.original, TimeoutError)
        assert error.original.args == ("backend deadline",)
        assert error.__cause__ is error.original
        assert report["fake"].ok


@pytest.mark.parametrize("timeout", [0, -1])
def test_an_expired_sync_benchmark_skips_search_and_keeps_lookup_errors(timeout: float) -> None:
    provider = FakeProvider()
    with WebRouter() as router:
        report = router.benchmark("q", providers=[provider, "not-a-provider"], timeout=timeout)

    assert not provider.requests
    skipped, missing = report.runs
    assert isinstance(skipped.error, BenchmarkTimeoutError)
    assert skipped.error.timeout == timeout
    assert isinstance(missing.error, ProviderNotFoundError)


@pytest.mark.parametrize("timeout", [0, -1])
def test_an_expired_sync_benchmark_skips_extract(timeout: float) -> None:
    provider = FakeExtractProvider()
    with WebRouter() as router:
        report = router.benchmark_extract("https://example.com", providers=[provider], timeout=timeout)

    assert not provider.calls
    assert isinstance(report["fake"].error, BenchmarkTimeoutError)


async def test_zero_timeout_skips_the_search_provider() -> None:
    provider = FakeProvider()
    async with AsyncWebRouter() as router:
        with patch.object(provider, "asearch", wraps=provider.asearch) as search:
            report = await router.benchmark("q", providers=[provider], timeout=0)

    search.assert_not_called()
    assert isinstance(report["fake"].error, BenchmarkTimeoutError)


async def test_zero_timeout_skips_the_extract_provider() -> None:
    provider = FakeExtractProvider()
    async with AsyncWebRouter() as router:
        with patch.object(provider, "aextract", wraps=provider.aextract) as extract:
            report = await router.benchmark_extract("https://example.com", providers=[provider], timeout=0)

    extract.assert_not_called()
    assert isinstance(report["fake"].error, BenchmarkTimeoutError)


class _Cancelled(FakeExtractProvider):
    cancelled = False

    async def aextract(self, request: ExtractRequest) -> ExtractResponse:
        try:
            return await asyncio.Future[ExtractResponse]()
        except asyncio.CancelledError as exc:
            self.cancelled = True
            raise TimeoutError("cleanup") from exc


async def test_a_timeout_during_cancellation_still_reports_the_comparison_deadline() -> None:
    provider = _Cancelled()
    async with AsyncWebRouter() as router:
        report = await router.benchmark_extract("https://example.com", providers=[provider], timeout=0.2)
    assert provider.cancelled
    assert isinstance(report["fake"].error, BenchmarkTimeoutError)
