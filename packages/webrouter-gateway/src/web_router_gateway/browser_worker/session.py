"""The one session a worker serves, from its open to its end."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable

from pydantic import BaseModel

from web_router.exceptions import BrowserActionError, BrowserActionTimeoutError, PageClosedError, ProviderError
from web_router_gateway.browser_worker.actions import Action, Goto, OpenSession
from web_router_gateway.browser_worker.browser import OpenBrowser
from web_router_gateway.browser_worker.constants import (
    ACTION_GRACE_SECONDS,
    END_CLOSED,
    END_EXPIRED,
    END_LOST,
    END_NOT_OPENED,
    END_UNCHECKED,
    LOG_ENDED,
    LOG_NOT_RELEASED,
    LOG_OPENED,
    MSG_ENDED_OPENING,
    MSG_STUCK,
    MSG_UNCHECKED,
    PROVIDER_LOCAL,
    REFUSALS,
    RELEASE_SECONDS,
    SETTLE_SECONDS,
    WORKER_PROG,
)
from web_router_gateway.browser_worker.control import Control
from web_router_gateway.browser_worker.link import Link
from web_router_gateway.browser_worker.usage import used

_LOG = logging.getLogger(WORKER_PROG)


class WorkerBusy(Exception):
    """The worker already has a session, or had one."""


class NoSuchSession(Exception):
    """The id is not the one of the session this worker has."""


class AddressRefused(Exception):
    """The page may not go there, or went there and was sent back."""


class OnlySession:
    """A place for one session. The caller picks its id, so it can close a session whose open it gave up on.

    A place is used once. A call that names another id, such as one meant for the session a worker had before it
    restarted, reaches nothing.
    """

    def __init__(self, open_browser: OpenBrowser, finished: Callable[[], None]) -> None:
        """
        Args:
            open_browser: Starts the browser.
            finished: Called once, when the session is over and the worker should exit.
        """
        self._open_browser = open_browser
        self._finished = finished
        self._id: str | None = None
        self._opening: asyncio.Task[Control] | None = None
        self._ending: asyncio.Task[None] | None = None

    @property
    def free(self) -> bool:
        return self._id is None

    async def open(self, session_id: str, request: OpenSession) -> None:
        """Start the browser. A worker whose browser does not start is finished too."""
        if not self.free:
            raise WorkerBusy
        self._id = session_id
        self._opening = asyncio.create_task(self._start(request))
        asyncio.get_running_loop().call_later(request.timeout, self._end, END_EXPIRED)
        await asyncio.wait([self._opening])  # goes on without a caller that gives up
        if self._ending is not None:
            await asyncio.shield(self._ending)
            raise ProviderError(PROVIDER_LOCAL, MSG_ENDED_OPENING)
        if failed := self._opening.exception():
            await asyncio.shield(self._end(END_NOT_OPENED))
            raise failed
        _LOG.info(LOG_OPENED, request.timeout)

    async def act(self, session_id: str, name: str, action: Action) -> BaseModel:
        """Run the action ``name``, after any before it, and see that it left the page where a page may be."""
        control = await self._opened(session_id)
        return await control.act(lambda link: link.typed.hiding(self._run(link, session_id, name, action)))

    async def take_over(self, session_id: str) -> None:
        """Give the page to a person, as :meth:`Control.take_over` does."""
        await (await self._opened(session_id)).take_over()

    async def hand_back(self, session_id: str) -> None:
        """Give the page to the agent again."""
        await (await self._opened(session_id)).hand_back()

    async def _run(self, link: Link, session_id: str, name: str, action: Action) -> BaseModel:
        if isinstance(action, Goto):
            _raise_refusal(link.guard.policy.refusal(action.url))
            with contextlib.suppress(AddressRefused):  # of the page this one replaces
                await self._settle(link, session_id, name)
        seconds = action.seconds() + ACTION_GRACE_SECONDS
        try:
            async with asyncio.timeout(seconds):
                if link.cut:  # the agent could not connect when it got the page back
                    await link.connect()
                async with link.covered(action):
                    result: BaseModel = await getattr(link.handle, name)(**dict(action))
        except TimeoutError as exc:
            stuck = MSG_STUCK.format(seconds=seconds)
            if link.cut:
                await asyncio.shield(self._end(END_LOST))
                raise PageClosedError(PROVIDER_LOCAL, session_id, name, stuck) from exc
            await self._settle(link, session_id, name)
            raise BrowserActionTimeoutError(PROVIDER_LOCAL, session_id, name, stuck) from exc
        except BrowserActionError as exc:
            if isinstance(exc, PageClosedError) or self._ending is not None or link.cut:
                await asyncio.shield(self._end(END_LOST))
                raise PageClosedError(exc.provider, exc.session_id, exc.action, exc.detail) from exc
            await self._settle(link, session_id, name)  # a navigation the guard stopped fails as one
            raise
        await self._settle(link, session_id, name)
        return result

    async def _settle(self, link: Link, session_id: str, name: str) -> None:
        """Refuse a page that is where it may not be. One that cannot be checked in time ends the session."""
        try:
            async with asyncio.timeout(SETTLE_SECONDS):
                reason = await link.guard.settle()
        except TimeoutError as exc:
            await asyncio.shield(self._end(END_UNCHECKED))
            raise PageClosedError(PROVIDER_LOCAL, session_id, name, MSG_UNCHECKED) from exc
        _raise_refusal(reason)

    async def close(self, session_id: str) -> None:
        """End the session at once, whatever it is doing."""
        self._current(session_id)
        await asyncio.shield(self._end(END_CLOSED))

    async def _start(self, request: OpenSession) -> Control:
        handle = await self._open_browser(request)
        link = Link(handle, self._lost)
        try:
            await link.connect()  # so a browser that cannot be driven never counts as open
        except BrowserActionError as exc:
            await handle.release()
            raise ProviderError(PROVIDER_LOCAL, exc.detail) from exc
        return Control(link)

    async def _opened(self, session_id: str) -> Control:
        opening = self._current(session_id)
        await asyncio.wait([opening])
        if opening.cancelled():
            raise ProviderError(PROVIDER_LOCAL, MSG_ENDED_OPENING)
        return opening.result()

    def _current(self, session_id: str) -> asyncio.Task[Control]:
        if self._opening is None or session_id != self._id:
            raise NoSuchSession
        return self._opening

    def _lost(self) -> None:
        if self._opening is not None and self._opening.done():  # before that, the start fails with the real reason
            self._end(END_LOST)

    def _end(self, reason: str) -> asyncio.Task[None]:
        if self._ending is None:
            self._ending = asyncio.create_task(self._release(reason))
        return self._ending

    async def _release(self, reason: str) -> None:
        assert self._opening is not None  # only a session that began ends
        try:
            async with asyncio.timeout(RELEASE_SECONDS):
                control = await self._opening
                await control.release()
        except Exception as exc:
            if reason != END_NOT_OPENED:
                _LOG.warning(LOG_NOT_RELEASED, type(exc).__name__)
        finally:
            _LOG.info(LOG_ENDED, reason, used())
            self._finished()


def _raise_refusal(reason: str | None) -> None:
    if reason is not None:
        for text, ours in REFUSALS.items():
            reason = reason.replace(text, ours)
        raise AddressRefused(reason)
