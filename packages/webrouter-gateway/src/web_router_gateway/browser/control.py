"""Who may act on a worker's page: the agent, a person or nobody. While it is not the agent, its calls are refused."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from enum import StrEnum

from web_router_gateway.api.registry import ApiCode, ApiError
from web_router_gateway.browser import constants as c

log = logging.getLogger(__name__)


class Holder(StrEnum):
    AGENT = "agent"
    PERSON = "person"
    NOBODY = "nobody"


class Takeover(StrEnum):
    """What became of the agent's last request for a person, until one takes over."""

    WAITING = "waiting"
    NOBODY_CAME = "nobody_came"


class Control:
    """Passes one page between its agent and a person.

    ``tell`` has the worker do it: ``tell("takeover")`` returns once nothing the agent began can still reach the page,
    and ``tell("handback")`` once the agent can act again. ``name`` is what the log calls the session.
    """

    def __init__(self, name: str, tell: Callable[[str], Awaitable[None]], clock: Callable[[], float]) -> None:
        self._name, self._tell, self._clock = name, tell, clock
        self._holder: Holder = Holder.AGENT
        self._takeover: Takeover | None = None
        self._changing = asyncio.Lock()
        self._since = self._acted = self._person_until = clock()
        self._turn = 0
        self._behind = 0.0
        """How far :meth:`idle_clock` is behind the real one."""

    def turn(self) -> int:
        """A number that changes each time the agent gets the page back."""
        self.state()
        return self._turn

    def state(self) -> tuple[Holder, Takeover | None]:
        """Who has the page now, and what became of the agent's request."""
        passed = self._clock() - self._since
        if self._takeover is Takeover.WAITING and passed >= c.WAITING_SECONDS:
            self._pass_to(Holder.AGENT, Takeover.NOBODY_CAME)
        elif self._holder is Holder.PERSON and self._clock() >= self._person_until:
            self._pass_to(Holder.NOBODY)
        return self._holder, self._takeover

    def check(self) -> None:
        """Refuse the agent's call while the agent does not have the page."""
        if self.state()[0] is not Holder.AGENT:
            raise ApiError(ApiCode.PERSON_IN_CONTROL, c.MSG_NOT_IN_CONTROL)

    def ask_for_person(self) -> None:
        """Take the page from the agent and wait for a person to take it."""
        self.check()
        self._pass_to(Holder.NOBODY, Takeover.WAITING)

    async def to_person(self, until: float | None = None, still: Callable[[], bool] = lambda: True) -> bool:
        """Give the page to a person, until ``until`` on the clock, or for :data:`~c.PERSON_SECONDS`.

        When the worker refuses, nobody has it until the next change. ``False``, and no change, when ``still`` says no
        once the change before this one is done.
        """
        async with self._changing:
            if not still():
                return False
            if self.state()[0] is not Holder.PERSON:
                self._pass_to(Holder.NOBODY)
                await self._tell("takeover")
                self._pass_to(Holder.PERSON)
                self._person_until = self._since + c.PERSON_SECONDS
            if until is not None:
                self._person_until = until
        return True

    def leave(self) -> None:
        """Note that the person who had the page is gone, so nobody has it."""
        if self.state()[0] is Holder.PERSON:
            self._pass_to(Holder.NOBODY)

    async def to_agent(self, still: Callable[[], bool] = lambda: True) -> bool:
        """Give the page back to the agent. ``False``, and no change, when ``still`` says no, as for a person."""
        async with self._changing:
            if not still():
                return False
            if self.state()[0] is not Holder.AGENT:
                self._pass_to(Holder.NOBODY)
                await self._tell("handback")
                self._pass_to(Holder.AGENT)
        return True

    def acted(self) -> None:
        """Note the end of one of the agent's actions, from which its idle time counts."""
        self._acted = self.idle_clock()

    def idle_clock(self) -> float:
        """The time the idle limit goes by. It stands still while a person is waited for or has the page, and each
        change of control sets it back to the last action, so the agent then has the whole idle time again."""
        holder, takeover = self.state()
        still = holder is Holder.PERSON or takeover is Takeover.WAITING
        return self._acted if still else self._clock() - self._behind

    def _pass_to(self, holder: Holder, takeover: Takeover | None = None) -> None:
        self._holder, self._takeover, self._since = holder, takeover, self._clock()
        self._turn += holder is Holder.AGENT
        self._behind = self._since - self._acted
        log.info(c.LOG_CONTROL, self._name, takeover or holder)
