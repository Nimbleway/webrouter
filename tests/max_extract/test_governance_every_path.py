"""Each governance outcome is the same type on every path ``admit`` covers, sync and async.

Neither error is a backend failure, so no chain loop takes one as a reason to try the next member.
Offline: every backend is a fake. Here beside the ``members`` fixture ``max`` needs.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from tests.attempts_helpers import CHAIN, TAVILY, fake_backends, routed
from tests.max_extract.conftest import REQUEST, _member, _race, _Recorder
from web_router import (
    AsyncWebRouter,
    GovernanceError,
    GovernanceUnavailable,
    GovernanceViolation,
    ProviderError,
    WebRouter,
)
from web_router.routing import Attempt, Deny, attempt_hooks

PAGE = {"url": "https://example.com/p/1"}


def _broken(attempt: Attempt) -> bool:
    raise RuntimeError("policy store down")


ANSWERS: dict[str, tuple[Callable[[Attempt], Any], type[GovernanceError]]] = {
    "deny": (lambda attempt: Deny("blocked"), GovernanceViolation),
    "raises": (_broken, GovernanceUnavailable),
    "none": (lambda attempt: None, GovernanceUnavailable),
}


def _sync(path: str) -> None:
    if path == "auto":
        WebRouter(provider_config=CHAIN).search("q")
    elif path == "named":
        WebRouter(provider_config=CHAIN).search("q", provider="tavily")
    elif path == "routed":
        routed(TAVILY).search("q")
    elif path == "max":
        _race("one", "two").extract(REQUEST)
    else:
        WebRouter().live_data("books_pdp", PAGE, provider="fake")


def _async(path: str) -> Awaitable[Any]:
    if path == "auto":
        return AsyncWebRouter(provider_config=CHAIN).search("q")
    if path == "named":
        return AsyncWebRouter(provider_config=CHAIN).search("q", provider="tavily")
    if path == "routed":
        router: AsyncWebRouter = routed(TAVILY, cls=AsyncWebRouter)
        return router.search("q")
    if path == "max":
        return _race("one", "two").aextract(REQUEST)
    return AsyncWebRouter().live_data("books_pdp", PAGE, provider="fake")


PATHS = ["auto", "named", "routed", "max", "live_data"]


@pytest.fixture
def backends(monkeypatch: pytest.MonkeyPatch, members: _Recorder, fake_live_data_provider: Any) -> _Recorder:
    fake_backends(monkeypatch)
    _member(members, "one")
    _member(members, "two")
    return members


def test_neither_outcome_is_a_backend_failure() -> None:
    assert not issubclass(GovernanceViolation, ProviderError)
    assert not issubclass(GovernanceUnavailable, ProviderError)


@pytest.mark.parametrize("answer", list(ANSWERS))
@pytest.mark.parametrize("path", PATHS)
def test_the_same_outcome_on_every_path(backends: _Recorder, path: str, answer: str) -> None:
    admit, expected = ANSWERS[answer]
    with attempt_hooks(admit=admit), pytest.raises(GovernanceError) as caught:
        _sync(path)
    assert type(caught.value) is expected and backends.started == []


@pytest.mark.parametrize("answer", list(ANSWERS))
@pytest.mark.parametrize("path", PATHS)
async def test_the_same_outcome_on_every_async_path(backends: _Recorder, path: str, answer: str) -> None:
    admit, expected = ANSWERS[answer]
    with attempt_hooks(admit=admit), pytest.raises(GovernanceError) as caught:
        await _async(path)
    assert type(caught.value) is expected and backends.started == []
