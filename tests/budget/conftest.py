"""What the budget tests share: a price list of their own, and an ``auto`` chain of three fake members per tool.

The members are named ``first``, ``second`` and ``third`` and answer unless
told to raise; the ``priced`` fixture (:mod:`tests.routing_helpers`) sets what
each is estimated to cost and take, so a test reads its prices beside its
assertions rather than in prices.json. ``tool`` is every method in turn.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

import pytest

from tests.conftest import FakeProvider
from tests.routing_helpers import MEMBERS, Table
from tests.routing_helpers import Tool as _Tool
from web_router import AsyncWebRouter, Budget, BudgetScope, WebRouter
from web_router.registry import register_provider, unregister_provider
from web_router.routing.pool import BudgetPool, chain_in_force
from web_router.types import SearchRequest

ARGS = {"search": "q", "extract": "https://a.test", "answer": "q", "research": "q", "browse": "t"}
"""What each tool is called with: its query, URL or task."""

__all__ = ["ARGS", "Chain", "Nesting", "Table", "acall", "call"]


@dataclass
class Chain:
    """Three members registered for one tool: who was called, and what each raises instead of answering."""

    tool: _Tool
    called: list[str] = field(default_factory=list)
    raises: dict[str, BaseException] = field(default_factory=dict)
    stalls: set[str] = field(default_factory=set)
    """Job members that never finish, so the caller's wait runs out."""
    sleeps: dict[str, float] = field(default_factory=dict)
    """Seconds a member takes before it answers or raises."""

    def auto(self) -> Any:
        return self.tool.auto(chain=[(name, {}) for name in MEMBERS])

    def member(self, name: str) -> type:
        chain, tool = self, self.tool

        def entry(self: Any, *args: Any) -> Any:
            chain.called.append(name)
            time.sleep(chain.sleeps.get(name, 0.0))
            if name in chain.raises:
                raise chain.raises[name]
            return getattr(tool.fake, tool.entry)(self, *args)

        def polls_before_done(self: Any) -> int:
            return 10**9 if name in chain.stalls else 0

        attrs = {"name": name, tool.entry: entry, "polls_before_done": property(polls_before_done)}
        return type(f"Budgeted_{name}", (tool.fake,), attrs)


@pytest.fixture
def chain(tool: _Tool) -> Iterator[Chain]:
    """``first``, ``second`` and ``third`` registered for ``tool``; unregistered after the test."""
    made = Chain(tool)
    for name in MEMBERS:
        tool.register(name, made.member(name))
    yield made
    for name in MEMBERS:
        tool.unregister(name)


def call(chain: Chain, budget: Budget | None, provider: Any = None, **options: Any) -> Any:
    """``tool`` through the sync router, on the chain's ``auto`` unless ``provider`` names another."""
    method = getattr(WebRouter(), chain.tool.name)
    return method(ARGS[chain.tool.name], provider=provider or chain.auto(), budget=budget, **options)


async def acall(chain: Chain, budget: Budget | None, provider: Any = None, **options: Any) -> Any:
    """As :func:`call`, through the async router."""
    method = getattr(AsyncWebRouter(), chain.tool.name)
    return await method(ARGS[chain.tool.name], provider=provider or chain.auto(), budget=budget, **options)


def scoped(chain: Chain, scope: BudgetScope, **options: object) -> object:
    """``chain``'s tool through ``scope``, on the chain's ``auto``."""
    return getattr(scope, chain.tool.name)(ARGS[chain.tool.name], provider=chain.auto(), **options)


def pool_in_force(router: object) -> BudgetPool | None:
    """The innermost pool ``router``'s calls spend from in this context, or ``None``."""
    chain = chain_in_force(router)
    return None if chain is None else chain.pools[0]


@pytest.fixture
def registered(fake_provider: object) -> Any:
    """Registers a search backend by name for the test, and unregisters it after."""
    names: list[str] = []

    def register(name: str, **entries: Any) -> None:
        register_provider(name, type(name.title(), (FakeProvider,), {"name": name, **entries}))
        names.append(name)

    yield register
    for name in names:
        unregister_provider(name)


Nesting = Callable[[Budget | None], None]
"""Registers ``wrapper`` and ``inner``: a search on ``wrapper`` first searches ``inner`` on a new router, under the
budget given."""


@pytest.fixture
def nesting(registered: Any) -> Nesting:
    """:data:`Nesting`, for a call nested on another router inside one that spends from a budget."""

    def register(inner: Budget | None) -> None:
        def wrapper(self: Any, search: SearchRequest) -> Any:
            WebRouter().search("inner", provider="inner", budget=inner)  # unpriced, with no measured p90
            return FakeProvider._respond(self, search)

        registered("wrapper", _search=wrapper)
        registered("inner")

    return register
