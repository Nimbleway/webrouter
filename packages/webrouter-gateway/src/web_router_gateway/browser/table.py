"""The browser sessions this process holds: one per key, and at most ``browser.max_sessions`` in all.

They live in this process only: another replica answers for them as for an unknown id, and a restart ends them.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable

from sqlalchemy import Engine

from web_router_gateway.api.registry import ApiCode, ApiError
from web_router_gateway.auth import Principal
from web_router_gateway.browser.constants import MSG_BETWEEN, MSG_NOT_OPEN, MSG_ONE_SESSION, MSG_TEAM_FULL, STOP_SECONDS
from web_router_gateway.browser.session import Session
from web_router_gateway.browser.workers import WorkerPool
from web_router_gateway.config.schema import GatewayConfig
from web_router_gateway.config.schema_browser import Captcha
from web_router_gateway.constants_providers import BROWSER_METHOD
from web_router_gateway.execution.errors import ExecutionCode, ExecutionError
from web_router_gateway.execution.grants import Grant
from web_router_gateway.execution.pipeline import Executor

log = logging.getLogger(__name__)


class Browsers:
    """Opens, finds and ends sessions. A key's session takes its place from its open until it is settled."""

    def __init__(
        self, config: GatewayConfig, executor: Executor, engine: Engine, *, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._config, self._executor, self._engine, self._clock = config, executor, engine, clock
        self._workers = WorkerPool(config.browser.workers, clock=clock) if config.browser.workers else None
        self._sessions: dict[str, Session] = {}
        self._stopping = False

    @property
    def captcha(self) -> Captcha | None:
        """What a session that solves CAPTCHAs is held to; ``None`` when this Gateway opens none."""
        return self._config.browser.captcha

    async def open(
        self, principal: Principal, grant: Grant, request_id: str, *, solve_captchas: bool = False
    ) -> Session:
        """A new session for ``principal``, once its vendor has opened it; ``request_id`` names its hold and its row.

        With ``solve_captchas``, it is held to the sites of :attr:`captcha` and charged its fee.
        """
        if not grant.allows_method(BROWSER_METHOD):
            raise ExecutionError(ExecutionCode.METHOD_NOT_ALLOWED)
        if (mine := self._sessions.get(principal.kid)) is not None:
            if mine.usable:  # named, since a client that gave up on its open never learned the id it has to close
                raise ApiError(ApiCode.INVALID_REQUEST, MSG_ONE_SESSION.format(id=mine.id))
            between = ExecutionError(ExecutionCode.GATEWAY_BUSY)
            between.message = MSG_BETWEEN
            raise between
        if self._stopping or len(self._sessions) >= self._config.browser.max_sessions:
            raise ExecutionError(ExecutionCode.GATEWAY_BUSY)
        self._refuse_full_team(principal.team)
        session = Session(
            self._config,
            self._executor,
            self._engine,
            principal,
            grant,
            request_id,
            self._clock,
            solve_captchas,
            self._workers,
        )
        self._sessions[principal.kid] = session
        session.task.add_done_callback(lambda _: self._sessions.pop(principal.kid))
        await session.opened()
        return session

    def _refuse_full_team(self, team: str | None) -> None:
        cap = self._config.browser.max_sessions_per_team
        if cap is not None and sum(one.team == team for one in self._sessions.values()) >= cap:
            full = ExecutionError(ExecutionCode.GATEWAY_BUSY)
            full.message = MSG_TEAM_FULL
            raise full

    def find(self, principal: Principal, session_id: str) -> Session:
        """``principal``'s open session ``session_id``: one refusal for an unknown, a settled or another key's id."""
        if not self.holds(principal, session_id):
            raise ApiError(ApiCode.INVALID_REQUEST, MSG_NOT_OPEN)
        return self._sessions[principal.kid]

    def holds(self, principal: Principal, session_id: object) -> bool:
        """Whether :meth:`find` would return a session for ``session_id``, which may be anything a caller sent."""
        session = self._sessions.get(principal.kid)
        return session is not None and session.id is not None and session.id == session_id

    async def aclose(self) -> None:
        """Refuse new sessions and end every open one, waiting :data:`STOP_SECONDS` at most.

        A session that never settles after that keeps its hold, which orphan recovery charges in full.
        """
        self._stopping = True
        sessions = list(self._sessions.values())
        for session in sessions:
            session.end()
        if sessions:
            _, unfinished = await asyncio.wait([session.task for session in sessions], timeout=STOP_SECONDS)
            if unfinished:
                log.warning("stopped with %d browser sessions unsettled; each may be charged in full", len(unfinished))
