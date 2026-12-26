"""A person's way to a worker's page: a link that works once, and the connection it opens, which the Gateway relays."""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
from collections.abc import AsyncIterator, Callable, Coroutine, MutableMapping
from contextlib import AbstractAsyncContextManager
from enum import StrEnum
from typing import Any, Protocol

from starlette.websockets import WebSocketDisconnect
from websockets.exceptions import ConnectionClosed, WebSocketException

from web_router_gateway.browser import constants as c
from web_router_gateway.browser.control import Control, Holder

log = logging.getLogger(__name__)

HAND_BACK = "hand_back"
"""The ``type`` of the one message of the person's that is for the Gateway and not for the page."""


class End(StrEnum):
    """Why a view ended."""

    HANDED_BACK = "handed_back"
    LEFT = "left"
    OVER = "over"
    """The person no longer has the page, or has it in a newer view, or its worker was lost."""
    TOO_LATE = "too_late"
    """The token stopped working while the page was on its way to someone else."""


class Viewer(Protocol):
    """The person's end. Starlette's ``WebSocket`` is one."""

    async def send_bytes(self, data: bytes) -> None: ...
    async def send_text(self, data: str) -> None: ...
    async def receive(self) -> MutableMapping[str, Any]: ...


class Worker(Protocol):
    """The worker's end. A connection of ``websockets`` is one."""

    async def send(self, message: str) -> None: ...
    def __aiter__(self) -> AsyncIterator[str | bytes]: ...


class LiveView:
    """The live view of one session.

    A link holds a code, which works once and for :data:`~c.LINK_SECONDS`. Opening it swaps the code for a token, with
    which the same person can connect again until their time is up or the agent has the page again. Neither is logged.
    """

    def __init__(
        self,
        name: str,
        control: Control,
        connect: Callable[[], AbstractAsyncContextManager[Any]],
        clock: Callable[[], float],
    ) -> None:
        self._name, self._control, self._connect, self._clock = name, control, connect, clock
        self._code: str | None = None
        self._token: str | None = None
        self._code_until = self._token_until = 0.0
        self._turn: int | None = None
        """The agent's turn the token is for, known once its person first asks for the page."""
        self._viewer: Viewer | None = None
        """The person who had the page last."""

    def link(self) -> str:
        """The code of a new link. One made before and not opened stops working."""
        self._code, self._code_until = secrets.token_urlsafe(32), self._clock() + c.LINK_SECONDS
        return self._code

    def start(self, code: str) -> str | None:
        """The token for ``code``, whose person's time begins now; ``None`` when it is not this session's."""
        if not _same(code, self._code) or self._clock() >= self._code_until:
            return None
        self._code, self._token = None, secrets.token_urlsafe(32)
        self._token_until, self._turn = self._clock() + c.PERSON_SECONDS, None
        return self._token

    def allows(self, token: str) -> bool:
        """Whether ``token`` still opens this view."""
        current = self._turn in (None, self._control.turn()) and self._clock() < self._token_until
        return current and _same(token, self._token)

    def _admits(self, token: str) -> bool:
        """The same, now that no other change of control is under way."""
        if self._turn is None:
            self._turn = self._control.turn()
        return self.allows(token)

    def seconds_left(self) -> int:
        """How long the person may still have the page."""
        return max(0, int(self._token_until - self._clock()))

    async def show(self, viewer: Viewer, token: str) -> End:
        """Give the page to the person at ``viewer``, who holds ``token``, and relay it until it ends.

        Nobody has the page after a person who left.

        Raises:
            ApiError: the page could not be taken from the agent.
            PageClosedError: its worker was lost.
        """
        if not await self._control.to_person(self._token_until, lambda: self._admits(token)):
            return End.TOO_LATE
        self._viewer = viewer
        try:
            async with self._connect() as worker:
                end = await self._relay(viewer, worker)
        except (WebSocketException, OSError, TimeoutError) as exc:
            log.warning(c.LOG_WORKER_LOST, self._name, type(exc).__name__)
            end = End.OVER
        finally:
            if self._viewer is viewer:  # else the page is in a newer view
                self._control.leave()
        if end is End.HANDED_BACK and not await self._control.to_agent(lambda: self._viewer is viewer):
            return End.OVER
        return end

    async def _relay(self, viewer: Viewer, worker: Worker) -> End:
        async def first(*ways: Coroutine[Any, Any, End]) -> End:
            tasks = [asyncio.create_task(way) for way in ways]
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                return next(task for task in tasks if task in done).result()
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

        return await first(_inputs(viewer, worker), _pictures(worker, viewer), self._while_in_control())

    async def _while_in_control(self) -> End:
        while self._control.state()[0] is Holder.PERSON:
            await asyncio.sleep(c.CHECK_SECONDS)
        return End.OVER


async def _pictures(worker: Worker, viewer: Viewer) -> End:
    async for message in worker:
        try:
            async with asyncio.timeout(c.VIEWER_SECONDS):
                await (viewer.send_text(message) if isinstance(message, str) else viewer.send_bytes(message))
        except TimeoutError:
            return End.LEFT
        except WebSocketDisconnect:
            await asyncio.sleep(c.VIEWER_SECONDS)  # what they sent before they left, a hand-back maybe, is still read
            return End.LEFT
    return End.OVER


async def _inputs(viewer: Viewer, worker: Worker) -> End:
    # Not Starlette's iter_text, which fails once a picture could not be sent, with messages still to come.
    while (came := await viewer.receive())["type"] == "websocket.receive":
        message = came["text"]
        if _hands_back(message):
            return End.HANDED_BACK
        try:
            await worker.send(message)  # which checks it
        except ConnectionClosed:
            return End.OVER
    return End.LEFT


def _hands_back(message: str) -> bool:
    try:
        return bool(json.loads(message) == {"type": HAND_BACK})
    except (ValueError, RecursionError):
        return False


def _same(given: str, kept: str | None) -> bool:
    return kept is not None and secrets.compare_digest(given.encode(errors="replace"), kept.encode())
