"""``budget()`` and ``log_spend()`` on the routers, kept apart so ``client.py`` stops growing.

:class:`~web_router.WebRouter` and :class:`~web_router.AsyncWebRouter` take these as
mixins. The scopes they return live in :mod:`web_router.client_scope`, which
imports the routers, so it is imported on first use.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from web_router.client_spend import SpendLogging
from web_router.routing import Budget

if TYPE_CHECKING:
    from web_router.client import AsyncWebRouter, WebRouter
    from web_router.client_scope import AsyncBudgetScope, BudgetScope


class SyncBudget(SpendLogging):
    def budget(self, limits: Budget, /) -> BudgetScope:
        """A budget several calls spend from, together.

        The scope covers ``search``, ``extract``, ``answer``, ``research``,
        ``browse``, ``submit_research``, ``submit_browse``, ``plan`` and ``run``,
        through the returned scope or directly on the router inside the
        ``with`` block. Calls to ``call_data_api`` and ``data_api_request``
        are outside the scope and may incur charges on the vendor account.

        The clock starts now. Each covered call's budget is the tighter of its own
        ``budget=`` and what is left, and each attempt reserves its estimate
        before it starts, so calls in parallel threads never overspend
        together: one that does not fit raises
        :class:`~web_router.BudgetExceededError` at once. The scope's
        ``status()`` reports what is spent, reserved and left. A thread
        started inside the block needs to call through the scope. See
        :mod:`web_router.routing.pool`.
        """
        from web_router.client_scope import BudgetScope

        return BudgetScope(cast("WebRouter", self), limits)


class AsyncBudget(SpendLogging):
    def budget(self, limits: Budget, /) -> AsyncBudgetScope:
        """As on the sync router, for ``async with``; asyncio tasks started inside the block spend from it."""
        from web_router.client_scope import AsyncBudgetScope

        return AsyncBudgetScope(cast("AsyncWebRouter", self), limits)
