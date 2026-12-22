"""An ``admit`` that cannot answer reaches the caller as ``GovernanceUnavailable``, from its error; nothing is sent.

The same on every path: ``auto``, a named backend, ``max`` and ``live_data``, sync and async.

Offline: every backend is a fake (:mod:`tests.attempts_helpers`, ``tests/max_extract/conftest.py`` and
``tests/_live_data_fake.py``); nothing is sent.
"""

from __future__ import annotations

import traceback
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import pytest

from tests._live_data_fake import FakeLiveDataProvider
from tests.attempts_helpers import CHAIN, fake_backends
from tests.max_extract.conftest import URL, _member, _Recorder
from web_router import AsyncWebRouter, GovernanceUnavailable, GovernanceViolation, WebRouter
from web_router.providers.exa import ExaProvider
from web_router.registry import unregister_extract_provider
from web_router.routing import Attempt, AttemptResult, Deny, attempt_hooks


@dataclass(frozen=True)
class Path:
    """One way a call reaches a backend: the router's config, the call to make, and what its backends were sent."""

    config: dict[str, Any] | None
    method: str
    args: tuple[Any, ...]
    kwargs: dict[str, Any]
    sent: Callable[[], list[Any]]


LIVE_DATA = ("books_pdp", {"url": "https://example.com/p/1"})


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
    yield Path(None, "live_data", LIVE_DATA, {"provider": "fake"}, lambda: ran)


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
    """An ``async def`` admit that denies everything, keeping each coroutine it made."""

    def __init__(self) -> None:
        self.made: list[Any] = []

    def __call__(self, attempt: Attempt) -> Any:
        self.made.append(self._deny())
        return self.made[-1]

    async def _deny(self) -> Deny:
        return Deny("not for this caller")

    def closed(self) -> bool:
        """Whether it was asked, and every coroutine it made was closed rather than left for the collector."""
        return bool(self.made) and all(coroutine.cr_frame is None for coroutine in self.made)


class Failing:
    """An admit whose policy store is down: it raises, from that cause, about ``tool``'s attempts (any, if ``None``)."""

    CAUSE = ConnectionError("no route to the policy store")

    def __init__(self, tool: str | None = None, *, cause: bool = True) -> None:
        self.tool, self.cause = tool, cause

    def __call__(self, attempt: Attempt) -> bool:
        if self.tool not in (None, attempt.tool):
            return True
        if self.cause:
            raise RuntimeError("policy store down") from self.CAUSE
        raise RuntimeError("policy store down")


def _as_raised(exc: BaseException, *, cause: BaseException | None = Failing.CAUSE) -> bool:
    """Whether ``exc`` fails closed from the hook's own error, kept with its own cause, and nothing of the router's
    carrier in its traceback."""
    shown = "".join(traceback.format_exception(exc))
    hook = exc.__cause__
    return (
        type(exc) is GovernanceUnavailable
        and type(hook) is RuntimeError
        and str(hook) == "policy store down"
        and hook.__cause__ is cause
        and "_Admit" not in shown
    )


def test_an_async_admit_can_deny(path: Path) -> None:
    admit = AsyncAdmit()
    with WebRouter(provider_config=path.config) as wr, attempt_hooks(admit=admit), pytest.raises(GovernanceViolation):
        getattr(wr, path.method)(*path.args, **path.kwargs)
    assert path.sent() == [] and admit.closed()


async def test_an_async_admit_can_deny_from_the_async_router(path: Path) -> None:
    async with AsyncWebRouter(provider_config=path.config) as wr:
        admit = AsyncAdmit()
        with attempt_hooks(admit=admit), pytest.raises(GovernanceViolation):
            await getattr(wr, path.method)(*path.args, **path.kwargs)
    assert path.sent() == [] and admit.closed()


def test_an_admit_error_reaches_the_caller_as_unavailable(path: Path) -> None:
    results: list[AttemptResult] = []
    hooks = attempt_hooks(admit=Failing(), on_result=results.append)
    with WebRouter(provider_config=path.config) as wr, hooks, pytest.raises(GovernanceUnavailable) as caught:
        getattr(wr, path.method)(*path.args, **path.kwargs)
    assert _as_raised(caught.value) and path.sent() == [] and results == []


async def test_an_admit_error_reaches_the_async_caller_as_unavailable(path: Path) -> None:
    results: list[AttemptResult] = []
    async with AsyncWebRouter(provider_config=path.config) as wr:
        with attempt_hooks(admit=Failing(), on_result=results.append), pytest.raises(GovernanceUnavailable) as caught:
            await getattr(wr, path.method)(*path.args, **path.kwargs)
    assert _as_raised(caught.value) and path.sent() == [] and results == []


def test_an_admit_error_in_a_nested_call_reaches_the_outer_caller_as_unavailable(
    fake_live_data_provider: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    router = WebRouter(provider_config=CHAIN)
    calls = fake_backends(monkeypatch)
    nested = SimpleNamespace(request=lambda *args, **kwargs: router.live_data(*LIVE_DATA, provider="fake"))
    monkeypatch.setattr(ExaProvider, "_client", property(lambda self: nested))
    with attempt_hooks(admit=Failing("live_data", cause=False)), pytest.raises(GovernanceUnavailable) as caught:
        router.search("q", provider="exa")
    assert _as_raised(caught.value, cause=None) and calls.tavily == [], "never re-labelled as Exa's failure"
