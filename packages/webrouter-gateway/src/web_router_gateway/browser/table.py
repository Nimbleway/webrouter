"""The browser sessions this process holds: ``browser.max_sessions_per_key`` a key, ``browser.max_sessions`` in all.

They live in this process only: another replica answers for them as for an unknown id, and a restart ends them.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from typing import cast

from sqlalchemy import Engine

from web_router_gateway.api.registry import ApiCode, ApiError
from web_router_gateway.auth import Principal
from web_router_gateway.browser.constants import MSG_BETWEEN, MSG_KEY_CAP, MSG_NOT_OPEN, STOP_SECONDS
from web_router_gateway.browser.session import Session
from web_router_gateway.config.schema import GatewayConfig
from web_router_gateway.constants_providers import BROWSER_METHOD
from web_router_gateway.execution.dispatch import HTTP_OK
from web_router_gateway.execution.errors import ExecutionCode, ExecutionError
from web_router_gateway.execution.grants import Grant
from web_router_gateway.execution.pipeline import Executor
from web_router_gateway.requests import ClaimError, NotSent, paid_call

log = logging.getLogger(__name__)


class Browsers:
    """Opens, finds and ends sessions. A session takes its place from its open until it is settled."""

    def __init__(
        self, config: GatewayConfig, executor: Executor, engine: Engine, *, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._config, self._executor, self._engine, self._clock = config, executor, engine, clock
        self._sessions: list[Session] = []
        self._stopping = False

    async def open(self, principal: Principal, grant: Grant, request_id: str, retry_key: str | None = None) -> Session:
        """A new session for ``principal``, once its vendor has opened it; ``request_id`` names its hold and its row.

        A repeated ``retry_key`` opens nothing: it gets the session it opened while that one is open in this process,
        and a :class:`ClaimError` after. The key is freed when the open failed with nothing opened, so nothing charged.
        """
        if not grant.allows_method(BROWSER_METHOD):
            raise ExecutionError(ExecutionCode.METHOD_NOT_ALLOWED)

        async def opening(claim: str) -> tuple[Session, int]:
            session = None
            try:
                session = self._start(principal, grant, request_id, claim)
                await session.opened()
            except Exception as error:
                if session is None or not session.asked:
                    raise NotSent from error
                raise
            return session, HTTP_OK

        claims = self._executor.claims
        try:
            return await paid_call(claims, principal, BROWSER_METHOD, retry_key, {}, request_id, opening)
        except NotSent as error:
            raise cast(BaseException, error.__cause__) from None
        except ClaimError as error:
            for session in self._of(principal):
                if session.claim == error.original_id and session.id and not session.closing():
                    return session
            raise

    def _start(self, principal: Principal, grant: Grant, request_id: str, claim: str) -> Session:
        mine = self._of(principal)
        if len(mine) >= self._config.browser.max_sessions_per_key:
            # Named, since a client that gave up on its open never learned the id it has to close.
            ids = ", ".join(session.id for session in mine if session.id)
            raise ApiError(ApiCode.INVALID_REQUEST, MSG_KEY_CAP.format(ids=ids) if ids else MSG_BETWEEN)
        if self._stopping or len(self._sessions) >= self._config.browser.max_sessions:
            raise ExecutionError(ExecutionCode.GATEWAY_BUSY)
        session = Session(self._config, self._executor, self._engine, principal, grant, request_id, self._clock, claim)
        self._sessions.append(session)
        session.task.add_done_callback(lambda _: self._sessions.remove(session))
        return session

    def _of(self, principal: Principal) -> list[Session]:
        return [session for session in self._sessions if session.kid == principal.kid]

    def find(self, principal: Principal, session_id: str) -> Session:
        """``principal``'s open session ``session_id``: one refusal for an unknown, a settled or another key's id."""
        for session in self._of(principal):
            if session.id == session_id:
                return session
        raise ApiError(ApiCode.INVALID_REQUEST, MSG_NOT_OPEN)

    async def aclose(self) -> None:
        """Refuse new sessions and end every open one, waiting :data:`STOP_SECONDS` at most.

        A session still ending then keeps its hold, which orphan recovery charges in full.
        """
        self._stopping = True
        sessions = list(self._sessions)
        for session in sessions:
            session.end()
        if sessions:
            _, unfinished = await asyncio.wait([session.task for session in sessions], timeout=STOP_SECONDS)
            if unfinished:
                log.warning("stopped with %d browser sessions unsettled; their full holds are charged", len(unfinished))
