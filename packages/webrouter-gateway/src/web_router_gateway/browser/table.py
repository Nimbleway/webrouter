"""The browser sessions this process holds: ``browser.max_sessions_per_key`` a key, ``browser.max_sessions`` in all.

They live in this process only: another replica answers for them as for an unknown id, and a restart ends them.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable
from typing import cast

from sqlalchemy import Engine

from web_router_gateway.api.registry import ApiCode, ApiError
from web_router_gateway.auth import Principal
from web_router_gateway.browser.constants import (
    MSG_BETWEEN,
    MSG_KEY_CAP,
    MSG_MAY_NOT_TAKE_OVER,
    MSG_NOT_FOR_TAKEOVER,
    MSG_NOT_OPEN,
    MSG_TEAM_FULL,
    STOP_SECONDS,
)
from web_router_gateway.browser.live_view import LiveView
from web_router_gateway.browser.session import Session
from web_router_gateway.browser.workers import WorkerPool
from web_router_gateway.config.schema import GatewayConfig
from web_router_gateway.config.schema_browser import Browser, Captcha
from web_router_gateway.constants_providers import BROWSER_METHOD
from web_router_gateway.execution.dispatch import HTTP_OK
from web_router_gateway.execution.errors import ExecutionCode, ExecutionError
from web_router_gateway.execution.grants import Grant
from web_router_gateway.execution.pipeline import Executor
from web_router_gateway.requests import ClaimCode, ClaimError, NotSent, paid_call

log = logging.getLogger(__name__)


class Browsers:
    """Opens, finds and ends sessions. A session takes its place from its open until it is settled."""

    def __init__(
        self, config: GatewayConfig, executor: Executor, engine: Engine, *, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._config, self._executor, self._engine, self._clock = config, executor, engine, clock
        self._workers = WorkerPool(config.browser.workers, clock=clock) if config.browser.workers else None
        self._sessions: list[Session] = []
        self._stopping = False

    @property
    def settings(self) -> Browser:
        """What the operator allows of the sessions."""
        return self._config.browser

    async def open(
        self,
        principal: Principal,
        grant: Grant,
        request_id: str,
        retry_key: str | None = None,
        *,
        solve_captchas: bool = False,
    ) -> Session:
        """A new session for ``principal``, once its vendor has opened it; ``request_id`` names its hold and its row.

        With ``solve_captchas``, it is held to the sites of ``browser.captcha`` and charged its fee.

        A repeated ``retry_key`` opens nothing: it gets the session it opened while that one is open in this process,
        and a :class:`ClaimError` after, or when it asks for something else. The key is
        freed when the open failed with nothing opened, so nothing charged.
        """
        if not grant.allows_method(BROWSER_METHOD):
            raise ExecutionError(ExecutionCode.METHOD_NOT_ALLOWED)
        captcha, body = self.settings.captcha if solve_captchas else None, {"solve_captchas": solve_captchas}

        async def opening(claim: str) -> tuple[Session, int]:
            session = None
            try:
                session = self._start(principal, grant, request_id, claim, captcha)
                await session.opened()
            except (Exception, asyncio.CancelledError) as error:  # a cancelled open asks no vendor from then on
                if session is None or not session.asked:
                    raise NotSent from error
                raise
            return session, HTTP_OK

        claims = self._executor.claims
        try:
            return await paid_call(claims, principal, BROWSER_METHOD, retry_key, body, request_id, opening)
        except NotSent as error:
            raise cast(BaseException, error.__cause__) from None
        except ClaimError as error:
            for session in self._of(principal):
                asked_the_same = error.code is not ClaimCode.CONFLICT
                if asked_the_same and session.claim == error.original_id and _usable(session):
                    return session
            raise

    def _start(
        self, principal: Principal, grant: Grant, request_id: str, claim: str, captcha: Captcha | None
    ) -> Session:
        mine = self._of(principal)
        if len(mine) >= self._config.browser.max_sessions_per_key:
            # Named, since a client that gave up on its open never learned the id it has to close.
            ids = ", ".join(str(session.id) for session in mine if _usable(session))
            raise ApiError(ApiCode.INVALID_REQUEST, MSG_KEY_CAP.format(ids=ids) if ids else MSG_BETWEEN)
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
            claim,
            captcha,
            self._workers,
        )
        self._sessions.append(session)
        session.task.add_done_callback(lambda _: self._sessions.remove(session))
        return session

    def _refuse_full_team(self, team: str | None) -> None:
        cap = self._config.browser.max_sessions_per_team
        if cap is not None and sum(one.team == team for one in self._sessions) >= cap:
            full = ExecutionError(ExecutionCode.GATEWAY_BUSY)
            full.message = MSG_TEAM_FULL
            raise full

    def _of(self, principal: Principal) -> list[Session]:
        return [session for session in self._sessions if session.kid == principal.kid]

    def find(self, principal: Principal, session_id: str) -> Session:
        """``principal``'s open session ``session_id``: one refusal for an unknown, a settled or another key's id."""
        for session in self._of(principal):
            if session.id == session_id:
                return session
        raise ApiError(ApiCode.INVALID_REQUEST, MSG_NOT_OPEN)

    def find_to_read(self, principal: Principal, session_id: str) -> Session:
        """As :meth:`find`, and for a key that may take the session over too."""
        with contextlib.suppress(ApiError, ExecutionError):
            return self.find_to_take_over(principal, session_id)
        return self.find(principal, session_id)

    def find_to_take_over(self, principal: Principal, session_id: str) -> Session:
        """The session of another key in ``principal``'s team, for a key that ``browser.takeover_keys`` lists."""
        for session in self.all_to_take_over(principal):
            if session.id == session_id:
                return session
        raise ApiError(ApiCode.INVALID_REQUEST, MSG_NOT_FOR_TAKEOVER)

    def all_to_take_over(self, principal: Principal) -> list[Session]:
        """Every session that :meth:`find_to_take_over` finds, for such a key."""
        if principal.kid not in self.settings.takeover_keys:
            refused = ExecutionError(ExecutionCode.METHOD_NOT_ALLOWED)
            refused.message = MSG_MAY_NOT_TAKE_OVER
            raise refused
        theirs = (one for one in self._sessions if one.team == principal.team and one.kid != principal.kid)
        return [one for one in theirs if one.id is not None]

    def live_views(self) -> list[tuple[Session, LiveView]]:
        """The live view of each session that a person can take over now."""
        return [(one, one.worker.live_view) for one in self._sessions if one.worker and _usable(one)]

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
                log.warning(
                    "stopped with %d browser sessions unsettled; all that is held for them is charged", len(unfinished)
                )


def _usable(session: Session) -> bool:
    """Whether the key can act in ``session`` now; it has an id a moment after its page opens."""
    return session.id is not None and not session.closing()
