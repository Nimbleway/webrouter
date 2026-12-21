"""An ``admit`` that cannot answer: nothing is sent on any path, ``auto``, a named backend, ``max`` or ``live_data``.

Offline: every backend is a fake (:mod:`tests.attempts_helpers`, ``tests/max_extract/conftest.py`` and
``tests/_live_data_fake.py``); nothing is sent.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

import pytest

from tests._live_data_fake import FakeLiveDataProvider
from tests.attempts_helpers import CHAIN, fake_backends
from tests.max_extract.conftest import URL, _member, _Recorder
from web_router import AsyncWebRouter, WebRouter
from web_router.registry import unregister_extract_provider
from web_router.routing import Attempt, attempt_hooks


@dataclass(frozen=True)
class Path:
    """One way a call reaches a backend: the router's config, the call to make, and what its backends were sent."""

    config: dict[str, Any] | None
    method: str
    args: tuple[Any, ...]
    kwargs: dict[str, Any]
    sent: Callable[[], list[Any]]


def _max(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    members = _Recorder()
    _member(members, "solo")
    yield Path({"max": {"chain": ["solo"]}}, "extract", (URL,), {"provider": "max"}, lambda: members.started)
    unregister_extract_provider("solo")


def _live_data(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    ran: list[Any] = []
    respond = FakeLiveDataProvider._respond

    def noted(self: FakeLiveDataProvider, request: Any) -> Any:
        ran.append(request)
        return respond(self, request)

    monkeypatch.setattr(FakeLiveDataProvider, "_respond", noted)
    yield Path(None, "live_data", ("books_pdp", {"url": "https://example.com/p/1"}), {"provider": "fake"}, lambda: ran)


def _searched(**kwargs: Any) -> Callable[[pytest.MonkeyPatch], Iterator[Path]]:
    def path(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
        calls = fake_backends(monkeypatch, 500)
        yield Path(CHAIN, "search", ("q",), kwargs, lambda: [*calls.exa, *calls.tavily])

    return path


PATHS = {"auto": _searched(), "named": _searched(provider="exa"), "max": _max, "live_data": _live_data}


@pytest.fixture(params=sorted(PATHS))
def path(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch, fake_live_data_provider: Any) -> Any:
    yield from PATHS[request.param](monkeypatch)


class AsyncAdmit:
    """An ``async def`` admit that would refuse everything, keeping each coroutine it made."""

    def __init__(self) -> None:
        self.made: list[Any] = []

    def __call__(self, attempt: Attempt) -> Any:
        self.made.append(self._refuse())
        return self.made[-1]

    async def _refuse(self) -> bool:
        return False

    def closed(self) -> bool:
        """Whether it was asked, and every coroutine it made was closed rather than left for the collector."""
        return bool(self.made) and all(coroutine.cr_frame is None for coroutine in self.made)


def _from(exc: BaseException | None, kind: type[BaseException]) -> bool:
    """Whether ``exc``, or an error it was raised from, is a ``kind``."""
    while exc is not None and not isinstance(exc, kind):
        exc = exc.__cause__
    return exc is not None


def test_an_async_admit_sends_nothing(path: Path) -> None:
    admit = AsyncAdmit()
    with WebRouter(provider_config=path.config) as wr, attempt_hooks(admit=admit), pytest.raises(Exception) as caught:
        getattr(wr, path.method)(*path.args, **path.kwargs)
    assert path.sent() == [] and _from(caught.value, TypeError) and admit.closed()


async def test_an_async_admit_sends_nothing_from_the_async_router(path: Path) -> None:
    async with AsyncWebRouter(provider_config=path.config) as wr:
        admit = AsyncAdmit()
        with attempt_hooks(admit=admit), pytest.raises(Exception) as caught:
            await getattr(wr, path.method)(*path.args, **path.kwargs)
    assert path.sent() == [] and _from(caught.value, TypeError) and admit.closed()
