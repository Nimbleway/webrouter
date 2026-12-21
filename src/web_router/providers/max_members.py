"""How ``max`` starts a member: only one the attempt hooks admit, each call metered as raced (:mod:`.raced`)."""

from __future__ import annotations

import asyncio
import contextvars
from collections.abc import Iterable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor

from web_router.providers._delegated import delegating
from web_router.providers.base import ExtractProvider
from web_router.routing.attempt_hooks import screened
from web_router.routing.attempts import Attempt
from web_router.routing.raced import araced, raced
from web_router.types import ExtractRequest, ExtractResponse


def unrefused(eligible: Iterable[tuple[int, str]], delegated: ExtractRequest) -> Iterator[tuple[int, str]]:
    """The ``(position, name)`` members of ``eligible`` the attempt hooks admit: one refused is never raced."""
    return (pair for pair in eligible if screened(Attempt(tool="extract", provider=pair[1], request=delegated)))


def submitted(
    pool: ThreadPoolExecutor, name: str, member: ExtractProvider, delegated: ExtractRequest
) -> Future[ExtractResponse]:
    """``member``'s extract of ``delegated``, submitted to ``pool`` in a copy of this context."""
    with delegating():
        return pool.submit(contextvars.copy_context().run, raced(name, delegated, member.extract), delegated)


def started(name: str, member: ExtractProvider, delegated: ExtractRequest) -> asyncio.Task[ExtractResponse]:
    """``member``'s async extract of ``delegated``, started as a task."""
    with delegating():
        return asyncio.create_task(araced(name, delegated, member.aextract)(delegated))
