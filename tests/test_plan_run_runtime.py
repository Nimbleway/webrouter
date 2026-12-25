"""``run()`` of a plan keeps the router's own protections: the hop cap, the cooldowns and ``max_concurrency``."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterator
from typing import Any

import pytest

from tests.conftest import FakeExtractProvider
from tests.deadline_helpers import _Clock
from tests.hop_helpers import hop_clock, hop_members, hop_router
from tests.test_cooldown import _Throttled
from web_router import AsyncWebRouter, Budget
from web_router.registry import (
    register_extract_provider,
    register_provider,
    unregister_extract_provider,
    unregister_provider,
)
from web_router.types import ExtractRequest, ExtractResponse

pytestmark = pytest.mark.usefixtures(hop_members.__name__)


class _Counted(FakeExtractProvider):
    """Reads for a moment, counting how many reads run at once."""

    name = "counted"
    running = 0
    peak = 0

    async def _aextract(self, request: ExtractRequest, urls: list[str]) -> ExtractResponse:
        type(self).running += 1
        type(self).peak = max(self.peak, self.running)
        await asyncio.sleep(0.05)
        type(self).running -= 1
        return self._respond(request, urls)


@pytest.fixture
def throttled(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(_Throttled, "calls", 0)
    register_provider("throttled", _Throttled)
    yield
    unregister_provider("throttled")


@pytest.fixture
def counted() -> Iterator[None]:
    _Counted.running = _Counted.peak = 0
    register_extract_provider("counted", _Counted)
    yield
    unregister_extract_provider("counted")


def _reader(**options: Any) -> AsyncWebRouter:
    return AsyncWebRouter(provider_config={"auto": {"chain": ["counted"]}}, **options)


def test_a_backend_that_hangs_leaves_the_next_one_half_the_runs_time(hop_clock: _Clock) -> None:
    router = hop_router()
    response = router.run(router.plan("q"), budget=Budget(time_limit_s=1))
    assert response.provider == "healthy"
    assert hop_clock.now == 0.5


async def test_an_async_run_moves_on_from_a_backend_that_hangs() -> None:
    router, started = hop_router(AsyncWebRouter), time.monotonic()
    response = await router.run(await router.plan("q"), budget=Budget(time_limit_s=1))
    assert response.provider == "healthy"
    assert time.monotonic() - started < 0.9


def test_the_routers_hop_timeout_caps_a_run_without_a_time_limit(hop_clock: _Clock) -> None:
    assert hop_router(hop_timeout=0.2).run("q").provider == "healthy"
    assert hop_clock.now == 0.2


@pytest.mark.usefixtures(hop_clock.__name__)
def test_a_run_without_a_time_limit_waits_for_a_slow_backend() -> None:
    assert hop_router(chain=("slow", "healthy")).run("q").provider == "slow"


@pytest.mark.usefixtures(throttled.__name__)
@pytest.mark.parametrize("status", [429, 402])
def test_a_throttled_backend_is_left_alone_by_the_next_run_and_the_next_call(
    monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    monkeypatch.setattr(_Throttled, "status", status)
    router = hop_router(chain=("throttled", "healthy"))
    assert router.run("q").provider == "healthy"
    again = router.run("q")
    assert again.provider == "healthy"
    assert [hop.error for hop in again.decision.hops] == ["cooling_down"]
    assert router.search("q").provider == "healthy"
    assert _Throttled.calls == 1


@pytest.mark.usefixtures(throttled.__name__)
async def test_an_async_run_leaves_a_backend_alone_that_a_call_found_throttled() -> None:
    router = hop_router(AsyncWebRouter, chain=("throttled", "healthy"))
    await router.search("q")
    assert (await router.run("q")).provider == "healthy"
    assert _Throttled.calls == 1


@pytest.mark.usefixtures(counted.__name__)
async def test_plans_and_calls_share_the_routers_concurrency_cap() -> None:
    async with _reader(max_concurrency=2) as router:
        plans = [await router.plan(f"read https://example.com/{n}", tool="extract") for n in range(4)]
        await asyncio.gather(*(router.run(plan) for plan in plans), router.extract("https://example.com/call"))
    assert _Counted.peak == 2


@pytest.mark.usefixtures(counted.__name__)
async def test_without_a_concurrency_cap_plans_run_side_by_side() -> None:
    async with _reader() as router:
        plans = [await router.plan(f"read https://example.com/{n}", tool="extract") for n in range(4)]
        await asyncio.gather(*(router.run(plan) for plan in plans))
    assert _Counted.peak == 4
