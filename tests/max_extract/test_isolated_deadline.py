"""The call's deadline running out during an isolated check ends the call as a deadline, and pages read are kept.

Offline: every backend is a fake. Here beside the ``members`` fixture ``max`` needs.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import Any

import pytest

from tests.max_extract.conftest import URLS, _member, _Recorder
from web_router import AsyncWebRouter, DeadlineExceededError, GovernanceUnavailable, ProviderError, WebRouter
from web_router.providers._deadline import call_deadline
from web_router.registry import register_extract_provider
from web_router.routing import Attempt, attempt_hooks, isolated
from web_router.types import ExtractRequest, ExtractResponse

CONFIG = {"auto": {"chain": {"extract": ["first", "second"]}}, "max": {"chain": ["first", "second"], "hedge": 5.0}}


def _sync(provider: str) -> ExtractResponse:
    with WebRouter(provider_config=CONFIG) as router:
        return router.extract(URLS[:2], provider=provider)


def _async(provider: str) -> ExtractResponse:
    async def extract() -> ExtractResponse:
        async with AsyncWebRouter(provider_config=CONFIG) as router:
            return await router.extract(URLS[:2], provider=provider)

    return asyncio.run(extract())


def _slow_once_a_member_ended(members: _Recorder) -> Callable[[Attempt], bool]:
    def check(attempt: Attempt) -> bool:
        if members.finished:
            time.sleep(1)
        return True

    return check


@pytest.mark.parametrize("extract", [_sync, _async])
@pytest.mark.parametrize("provider", ["auto", "max"])
def test_pages_already_read_are_kept(
    members: _Recorder, extract: Callable[[str], ExtractResponse], provider: str
) -> None:
    _member(members, "first", serves=1)
    _member(members, "second")
    with call_deadline(0.4), attempt_hooks(admit=isolated(_slow_once_a_member_ended(members))):
        response = extract(provider)
    assert response.urls == URLS[:1] and [failure.url for failure in response.failures] == URLS[1:2]
    assert members.started == ["first"], "nothing is sent to the member the check was asked about"


@pytest.mark.parametrize("extract", [_sync, _async])
@pytest.mark.parametrize("provider", ["auto", "max", "first"])
def test_with_no_page_read_the_call_raises_its_deadline(
    members: _Recorder, extract: Callable[[str], ExtractResponse], provider: str
) -> None:
    _member(members, "first")
    _member(members, "second")
    hung = isolated(lambda attempt: time.sleep(1) or True)
    with call_deadline(0.1), attempt_hooks(admit=hung), pytest.raises(DeadlineExceededError, match=r"0\.1s deadline"):
        extract(provider)
    assert members.started == []


def test_a_hedged_race_names_the_member_the_deadline_left_unstarted(members: _Recorder) -> None:
    _member(members, "first", raises=ProviderError("first", "HTTP 500"))
    _member(members, "second")
    admit = isolated(_slow_once_a_member_ended(members))
    with call_deadline(0.4), attempt_hooks(admit=admit), pytest.raises(ProviderError, match=r"second.*0\.4s deadline"):
        _sync("max")
    assert members.started == ["first"]


@pytest.mark.parametrize("extract", [_sync, _async])
def test_a_hedged_race_says_time_ran_out_when_its_first_member_fails_late(
    members: _Recorder, extract: Callable[[str], ExtractResponse], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The members the hedge held back were never tried: the error must not read as if every backend had refused."""

    class Late(_member(members, "first")):  # type: ignore[misc]
        def _extract(self, request: ExtractRequest, urls: list[str]) -> ExtractResponse:
            time.sleep(0.3)
            raise ProviderError("first", "HTTP 401", kind="auth")

        async def _aextract(self, request: ExtractRequest, urls: list[str]) -> ExtractResponse:
            return self._extract(request, urls)

    register_extract_provider("first", Late)
    _member(members, "second")
    _member(members, "third")
    monkeypatch.setitem(CONFIG["max"], "chain", ["first", "second", "third"])
    named = r"401.*second.*0\.2s deadline.*third.*0\.2s deadline"
    with call_deadline(0.2), pytest.raises(ProviderError, match=named) as caught:
        extract("max")
    assert caught.value.kind != "auth" and members.started == []


def test_a_deadline_of_a_call_the_hook_made_is_not_this_calls(members: _Recorder) -> None:
    _member(members, "first")
    _member(members, "second")

    def asks_with_its_own_deadline(attempt: Attempt) -> Any:
        with call_deadline(0.05):
            return isolated(lambda attempt: time.sleep(1) or True)(attempt)

    with call_deadline(30), attempt_hooks(admit=asks_with_its_own_deadline), pytest.raises(GovernanceUnavailable):
        _sync("auto")
    assert members.started == []
