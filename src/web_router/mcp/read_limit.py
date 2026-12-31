"""A ``web_run`` page read: one time limit over every backend, and an error at it that points to another source.

Kept apart from :mod:`web_router.mcp.routing`, which plans the call, so that file stops growing.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from web_router._empty import empty_response
from web_router.constants import DEADLINE_TOLERANCE
from web_router.constants_mcp_router import MCP_MSG_READ_LIMIT, MCP_READ_LIMIT_S
from web_router.exceptions import DeadlineExceededError, ProviderError
from web_router.providers._deadline import call_deadline, current_deadline
from web_router.routing.contract import Budget
from web_router.routing.plan_type import Plan

if TYPE_CHECKING:
    from web_router.client import AsyncWebRouter
    from web_router.client_plan import RunResponse


class ReadLimitError(DeadlineExceededError):
    """A page read ran out of time with no text. Not ``retryable``: the same page would be as slow again."""

    retryable = False

    def __init__(self, provider: str, seconds: float, cause: DeadlineExceededError | ProviderError | None) -> None:
        super().__init__(provider, seconds)
        self.tried_errors = getattr(cause, "failures", None) or getattr(cause, "tried_errors", {})
        limit = MCP_MSG_READ_LIMIT.format(seconds=seconds)
        self.args = (limit if cause is None else f"{limit} {cause}",)


async def read_page(router: AsyncWebRouter, plan: Plan, budget: Budget | None) -> RunResponse:
    """``plan``, an extract, run within :data:`MCP_READ_LIMIT_S` or the call's own shorter limit.

    A read the limit ends can come back as an error, as each URL's failure or as a blank page an earlier backend
    returned. None of them is text the agent can use, so each raises :class:`ReadLimitError`.
    """
    with call_deadline(MCP_READ_LIMIT_S):
        deadline = current_deadline()
        try:
            response = await router.run(plan, budget=budget)
        except (DeadlineExceededError, ProviderError) as exc:
            if deadline is None or deadline.left() > DEADLINE_TOLERANCE:
                raise
            raise ReadLimitError(exc.provider, deadline.seconds, exc) from exc
        if deadline is not None and deadline.left() <= DEADLINE_TOLERANCE and empty_response(response):
            raise ReadLimitError(response.provider, deadline.seconds, None)
        return response
