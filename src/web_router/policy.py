"""Opt-in checks before search and extract dispatch.

Pass a callable as ``policy=`` on either router. Return True to allow an attempt
or False to stop the call. AsyncWebRouter also accepts an awaitable result.
The hook sees each direct provider or sequential auto candidate, including
retries of just the failed URLs. Parallel max extraction is unavailable with
a policy. Other tools, routing decisions and calls made directly on provider
objects are outside this contract. Hooks should bound their own running time.
"""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Literal

from web_router.constants import PROVIDER_AUTO, PROVIDER_MAX
from web_router.constants_production import MSG_POLICY_DENIED, MSG_POLICY_MAX, MSG_POLICY_UNAVAILABLE
from web_router.exceptions import WebRouterError
from web_router.routing.attempts import Attempt, refunded
from web_router.types import ExtractRequest, SearchRequest


@dataclass(frozen=True, slots=True)
class PolicyInput:
    """The candidate and normalized input. Queries and URLs may contain sensitive data."""

    tool: Literal["search", "extract"]
    provider: str
    query: str | None = None
    urls: tuple[str, ...] = ()


Policy = Callable[[PolicyInput], bool | Awaitable[bool]]
"""A decision for one candidate. Only True permits dispatch."""


class PolicyError(WebRouterError):
    """The call stopped before dispatch."""


class PolicyDeniedError(PolicyError):
    """The policy explicitly refused this attempt."""


class PolicyUnavailableError(PolicyError):
    """The policy could not supply a valid decision."""


_POLICY: ContextVar[Policy | None] = ContextVar("web_router_policy", default=None)


@contextmanager
def policy_scope(policy: Policy | None) -> Iterator[None]:
    """Bind one router's policy for the duration of its call."""
    token = _POLICY.set(policy)
    try:
        yield
    finally:
        _POLICY.reset(token)


def _decision(policy: Policy, attempt: Attempt, backend: object) -> bool | Awaitable[bool]:
    if backend is not None and attempt.provider == PROVIDER_AUTO:
        from web_router.providers.auto import AutoExtractProvider, AutoProvider

        if type(backend) in (AutoProvider, AutoExtractProvider):
            return True  # The chain and document parser check their own attempts.
    request = attempt.request
    if isinstance(request, SearchRequest):
        return policy(PolicyInput("search", attempt.provider, query=request.query))
    if isinstance(request, ExtractRequest):
        if attempt.provider == PROVIDER_MAX:
            raise PolicyUnavailableError(MSG_POLICY_MAX)
        return policy(PolicyInput("extract", attempt.provider, urls=tuple(request.urls)))
    return True


@contextmanager
def _checked(attempt: Attempt) -> Iterator[None]:
    try:
        yield
    except BaseException as exc:
        refunded(attempt)
        if isinstance(exc, Exception) and not isinstance(exc, PolicyError):
            raise PolicyUnavailableError(MSG_POLICY_UNAVAILABLE) from exc
        raise


def _require_allowed(result: object) -> None:
    if result is False:
        raise PolicyDeniedError(MSG_POLICY_DENIED)
    if result is not True:
        raise PolicyUnavailableError(MSG_POLICY_UNAVAILABLE)


def check_policy(attempt: Attempt | None, backend: object = None) -> None:
    """Stop before dispatch on denial, error or a non-boolean reply."""
    if attempt is None or (policy := _POLICY.get()) is None:
        return
    with _checked(attempt):
        result = _decision(policy, attempt, backend)
        if inspect.iscoroutine(result):
            result.close()
        _require_allowed(result)


async def acheck_policy(attempt: Attempt | None, backend: object = None) -> None:
    """Check a synchronous or asynchronous decision before dispatch."""
    if attempt is None or (policy := _POLICY.get()) is None:
        return
    with _checked(attempt):
        result = _decision(policy, attempt, backend)
        if inspect.isawaitable(result):
            result = await result
        _require_allowed(result)
