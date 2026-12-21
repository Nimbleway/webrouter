"""An ``admit`` that passes over every backend ends ``auto`` and ``max`` the same way: nothing is sent.

``False`` passes a backend over on both paths, so a walk or race left with none fails as it would with
no backend to try; a caller that wants a typed refusal returns ``Deny``. Offline: every backend is a fake.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from tests.attempts_helpers import CHAIN, fake_backends
from tests.max_extract.conftest import REQUEST, _member, _race, _Recorder
from web_router import AllProvidersFailedError, AsyncWebRouter, WebRouter
from web_router.routing import Attempt, attempt_hooks

ADMITTED = {"auto": "exa", "max": "one"}


def _sync(path: str) -> Any:
    if path == "auto":
        return WebRouter(provider_config=CHAIN).search("q")
    return _race("one", "two").extract(REQUEST)


def _async(path: str) -> Awaitable[Any]:
    if path == "auto":
        return AsyncWebRouter(provider_config=CHAIN).search("q")
    return _race("one", "two").aextract(REQUEST)


def _only(name: str | None) -> Callable[[Attempt], bool]:
    return lambda attempt: attempt.provider == name


@pytest.fixture
def backends(monkeypatch: pytest.MonkeyPatch, members: _Recorder) -> _Recorder:
    fake_backends(monkeypatch)
    _member(members, "one")
    _member(members, "two")
    return members


@pytest.mark.parametrize("path", list(ADMITTED))
def test_every_backend_passed_over_fails_alike(backends: _Recorder, path: str) -> None:
    with attempt_hooks(admit=_only(None)), pytest.raises(AllProvidersFailedError):
        _sync(path)
    assert backends.started == []


@pytest.mark.parametrize("path", list(ADMITTED))
async def test_every_backend_passed_over_fails_alike_async(backends: _Recorder, path: str) -> None:
    with attempt_hooks(admit=_only(None)), pytest.raises(AllProvidersFailedError):
        await _async(path)
    assert backends.started == []


@pytest.mark.parametrize("path", list(ADMITTED))
def test_one_backend_admitted_answers(backends: _Recorder, path: str) -> None:
    with attempt_hooks(admit=_only(ADMITTED[path])):
        assert _sync(path) is not None


@pytest.mark.parametrize("path", list(ADMITTED))
async def test_one_backend_admitted_answers_async(backends: _Recorder, path: str) -> None:
    with attempt_hooks(admit=_only(ADMITTED[path])):
        assert await _async(path) is not None
