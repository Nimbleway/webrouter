"""The one session a worker serves, from its open to its end."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

from pydantic import BaseModel

from web_router.exceptions import BrowserActionError, BrowserActionTimeoutError, PageClosedError, ProviderError
from web_router.mcp.navigation import NavigationGuard, NavigationPolicy
from web_router.providers.base import AsyncBrowserHandle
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
from web_router_gateway.browser_worker.refusals import hide_refusals
from web_router_gateway.browser_worker.tabs import close_refused_tabs
from web_router_gateway.browser_worker.usage import used

if TYPE_CHECKING:
    from playwright.async_api import Page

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
        self._opening: asyncio.Task[tuple[AsyncBrowserHandle, NavigationGuard]] | None = None
        self._ending: asyncio.Task[None] | None = None
        self._acting = asyncio.Lock()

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
        """Run the action ``name``, after any before it, and see that it left the page where a page may be.

        Its time starts when its turn comes. A page refused since the last action stops it, unless it is a goto.
        """
        opening = self._current(session_id)
        await asyncio.wait([opening])
        if opening.cancelled():
            raise ProviderError(PROVIDER_LOCAL, MSG_ENDED_OPENING)
        handle, guard = opening.result()
        async with self._acting:
            if isinstance(action, Goto):
                _raise_refusal(guard.policy.refusal(action.url))
            with contextlib.suppress(AddressRefused) if isinstance(action, Goto) else contextlib.nullcontext():
                await self._settle(guard, session_id, name, before=True)
            seconds = action.seconds() + ACTION_GRACE_SECONDS
            try:
                async with asyncio.timeout(seconds):
                    result: BaseModel = await getattr(handle, name)(**dict(action))
            except TimeoutError as exc:
                await self._settle(guard, session_id, name)
                detail = MSG_STUCK.format(seconds=seconds)
                raise BrowserActionTimeoutError(PROVIDER_LOCAL, session_id, name, detail) from exc
            except BrowserActionError as exc:
                if isinstance(exc, PageClosedError) or self._ending is not None:
                    await asyncio.shield(self._end(END_LOST))
                    raise PageClosedError(exc.provider, exc.session_id, exc.action, exc.detail) from exc
                await self._settle(guard, session_id, name)  # a navigation the guard stopped fails as one
                raise
            await self._settle(guard, session_id, name)
            return result

    async def _settle(self, guard: NavigationGuard, session_id: str, name: str, *, before: bool = False) -> None:
        """Refuse a page that is where it may not be. One that cannot be checked in time ends the session."""
        try:
            async with asyncio.timeout(SETTLE_SECONDS):
                reason = await guard.settle(before=before)
        except TimeoutError as exc:
            await asyncio.shield(self._end(END_UNCHECKED))
            raise PageClosedError(PROVIDER_LOCAL, session_id, name, MSG_UNCHECKED) from exc
        _raise_refusal(reason)

    async def close(self, session_id: str) -> None:
        """End the session at once, whatever it is doing."""
        self._current(session_id)
        await asyncio.shield(self._end(END_CLOSED))

    async def _start(self, request: OpenSession) -> tuple[AsyncBrowserHandle, NavigationGuard]:
        handle = await self._open_browser(request)
        guard = NavigationGuard(NavigationPolicy(allow_private=False))

        async def connected(page: Page) -> None:
            page.on("crash", self._lost)
            page.on("close", self._lost)  # as when the browser itself dies
            hide_refusals(page, guard)
            await guard.install(page)
            close_refused_tabs(page, guard.policy)

        handle.on_connect(connected)
        try:
            await handle.snapshot()  # connects, so a browser that cannot be driven never counts as open
        except BrowserActionError as exc:
            try:
                await handle.release()
            except ProviderError as left:
                _LOG.warning(LOG_NOT_RELEASED, type(left).__name__, exc_info=True)
            raise ProviderError(PROVIDER_LOCAL, exc.detail) from exc
        return handle, guard

    def _current(self, session_id: str) -> asyncio.Task[tuple[AsyncBrowserHandle, NavigationGuard]]:
        if self._opening is None or session_id != self._id:
            raise NoSuchSession
        return self._opening

    def _lost(self, _page: Page) -> None:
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
                handle, _ = await self._opening
                await handle.release()
        except Exception as exc:
            if reason != END_NOT_OPENED:
                _LOG.warning(LOG_NOT_RELEASED, type(exc).__name__, exc_info=True)
        finally:
            _LOG.info(LOG_ENDED, reason, used())
            self._finished()


def _raise_refusal(reason: str | None) -> None:
    if reason is not None:
        for text, ours in REFUSALS.items():
            reason = reason.replace(text, ours)
        raise AddressRefused(reason)
