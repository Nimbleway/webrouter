"""How ``max`` starts a member: only one the attempt hooks admit, each call metered as raced (:mod:`.raced`)."""

from __future__ import annotations

import asyncio
import contextvars
from collections.abc import Iterable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass

from web_router.governance.events import screened, settled
from web_router.providers._delegated import delegating
from web_router.providers.base import ExtractProvider
from web_router.routing.attempts import Attempt
from web_router.routing.raced import araced, raced
from web_router.types import ExtractRequest, ExtractResponse


def unrefused(eligible: Iterable[tuple[int, str]], delegated: ExtractRequest) -> Iterator[tuple[int, str]]:
    """The ``(position, name)`` members of ``eligible`` the attempt hooks admit: one refused is never raced."""
    return (pair for pair in eligible if screened(Attempt(tool="extract", provider=pair[1], request=delegated)))


@dataclass(frozen=True)
class Hedged:
    """The members a hedge holds back, each asked of the attempt hooks again as it starts.

    One an ``admit`` refuses while the first runs is never sent, so it costs nothing. Its length counts every one held.
    """

    runners: list[tuple[str, ExtractProvider]]
    delegated: ExtractRequest

    def __len__(self) -> int:
        return len(self.runners)

    def __iter__(self) -> Iterator[tuple[str, ExtractProvider]]:
        return (
            one for one in self.runners if screened(Attempt(tool="extract", provider=one[0], request=self.delegated))
        )


def submitted(
    pool: ThreadPoolExecutor, name: str, member: ExtractProvider, delegated: ExtractRequest
) -> Future[ExtractResponse]:
    """``member``'s extract of ``delegated``, submitted to ``pool`` in a copy of this context."""
    settled(Attempt(tool="extract", provider=name, request=delegated), True)
    with delegating():
        return pool.submit(contextvars.copy_context().run, raced(name, delegated, member.extract), delegated)


def started(name: str, member: ExtractProvider, delegated: ExtractRequest) -> asyncio.Task[ExtractResponse]:
    """``member``'s async extract of ``delegated``, started as a task."""
    settled(Attempt(tool="extract", provider=name, request=delegated), True)
    with delegating():
        return asyncio.create_task(araced(name, delegated, member.aextract)(delegated))
