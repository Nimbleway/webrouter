"""Who drives the page: the agent, a person or nobody, and never two of them."""

from __future__ import annotations

import asyncio
import logging
import traceback
from collections.abc import Callable, Coroutine
from typing import TYPE_CHECKING, Any, Literal, TypeVar

from web_router_gateway.browser_worker.constants import (
    FINISH_SECONDS,
    HAND_BACK_SECONDS,
    LOG_NOT_AT_REST,
    LOG_NOT_PASSED,
    REST_SECONDS,
    TAKEOVER_SECONDS,
    WORKER_PROG,
)
from web_router_gateway.browser_worker.link import Link
from web_router_gateway.browser_worker.quiet import idle
from web_router_gateway.browser_worker.typed import Typed

if TYPE_CHECKING:
    from playwright.async_api import Page

_LOG = logging.getLogger(WORKER_PROG)
_T = TypeVar("_T")


class AgentNotInControl(Exception):
    """A person, or nobody, has the page. The agent's action did not run, or was cut short."""


class PersonNotInControl(Exception):
    """The agent, or nobody, has the page, so there is nothing for a person to see."""


class TakeoverRefused(Exception):
    """The page did not come to rest, so nobody has it."""


class Control:
    """Runs the agent's actions one at a time, and passes the page between the agent and a person."""

    def __init__(self, link: Link) -> None:
        self._link = link
        self._holder: Literal["agent", "person"] | None = "agent"
        self._acting = asyncio.Lock()
        self._changing = asyncio.Lock()
        self._work: asyncio.Task[Any] | None = None
        self._view: asyncio.Task[None] | None = None

    @property
    def typed(self) -> Typed:
        """What the person typed."""
        return self._link.typed

    async def act(self, action: Callable[[Link], Coroutine[Any, Any, _T]]) -> _T:
        """Run ``action`` after any before it, if the agent still has the page then."""
        self._agents_turn()
        async with self._acting:
            self._agents_turn()
            self._work = work = asyncio.create_task(action(self._link))
            try:
                return await work
            except asyncio.CancelledError:
                self._agents_turn()
                raise

    async def take_over(self) -> None:
        """Give the page to a person, once nothing the agent began can still reach it.

        Raises:
            TakeoverRefused: if a part of the page never answers. Nobody has it then, until the next
                :meth:`take_over` or :meth:`hand_back`.
        """
        async with self._changing:
            if self._holder == "person":
                return
            self._holder = None
            if not await self._rests(FINISH_SECONDS):
                raise TakeoverRefused
            try:
                async with asyncio.timeout(TAKEOVER_SECONDS):
                    await idle(await self._link.to_person())
            except Exception as exc:
                _warn(LOG_NOT_PASSED, exc)
                raise TakeoverRefused from exc
            self._holder = "person"

    async def view(self, show: Callable[[Page], Coroutine[Any, Any, None]]) -> None:
        """Run ``show`` on the page a person has, until it ends or they lose the page. The next view ends this one."""
        async with self._changing:
            if self._holder != "person" or self._link.page is None:
                raise PersonNotInControl
            await self._end_view()
            self._view = view = asyncio.create_task(show(self._link.page))
        try:
            await asyncio.wait([view])
            if not view.cancelled():
                view.result()
        finally:
            view.cancel()

    async def hand_back(self) -> None:
        """Give the page to the agent. One that never comes to rest is emptied."""
        async with self._changing:
            if self._holder == "agent":
                return
            self._holder = None
            await self._end_view(HAND_BACK_SECONDS)
            if not await self._rests(HAND_BACK_SECONDS):
                await self._link.empty()
            await self._link.to_agent()
            self._holder = "agent"

    async def release(self) -> None:
        """End the browser, whoever has the page."""
        self._holder = None
        await self._end_view()
        await self._link.release()

    async def _end_view(self, seconds: float = 0) -> None:
        """End the view, after ``seconds`` for it to do what a person who just left had sent."""
        if self._view is not None:
            await asyncio.wait([self._view], timeout=seconds)
            self._view.cancel()
            await asyncio.wait([self._view])

    def _agents_turn(self) -> None:
        if self._holder != "agent":
            raise AgentNotInControl

    async def _rests(self, seconds: float) -> bool:
        """Whether the agent's action, and the page after it, are done. After ``seconds`` they are stopped."""
        if await self._done(seconds):
            return True
        if self._work is not None:
            self._work.cancel()
            await asyncio.wait([self._work])
        await self._link.stop()
        return await self._done(REST_SECONDS)

    async def _done(self, seconds: float) -> bool:
        try:
            async with asyncio.timeout(seconds), self._acting:
                if self._link.page is not None:
                    await idle(self._link.page)
        except TimeoutError:
            return False
        except Exception as exc:
            _warn(LOG_NOT_AT_REST, exc)
            return False
        return True


def _warn(message: str, exc: Exception) -> None:
    """Log what ``exc`` is and where it was raised. Not its text, which can quote the page."""
    _LOG.warning(message, type(exc).__name__, "".join(traceback.format_tb(exc.__traceback__)))
