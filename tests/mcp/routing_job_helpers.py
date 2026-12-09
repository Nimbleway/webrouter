"""Shared fake research routing and members for the MCP web_run tests."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from tests.conftest import FakeResearchProvider
from tests.mcp.conftest import CONFIG
from tests.routing_helpers import MEMBERS
from web_router import RouteDecision, RouteRequest
from web_router.constants_mcp import ENV_MCP_ROUTER
from web_router.mcp.routing_config import McpRouting
from web_router.mcp.tools import WebRouterTools
from web_router.registry import register_research_provider, unregister_research_provider


def route_to_research(req: RouteRequest) -> RouteDecision:
    """An operator's router that always researches."""
    return RouteDecision(tools=["research"], reason="operator")


def researching(**options: Any) -> WebRouterTools:
    """A session whose ``web_run`` always researches, over the fake members."""
    routing = McpRouting.from_environ({ENV_MCP_ROUTER: f"{__name__}:route_to_research"})
    return WebRouterTools(routing.build(provider_config=CONFIG), routing=routing, **options)


def as_research_members(cls: type[FakeResearchProvider]) -> Iterator[None]:
    """``cls`` registered for research as ``first``, ``second`` and ``third``, for the test."""
    for name in MEMBERS:
        register_research_provider(name, type(f"{cls.__name__}_{name}", (cls,), {"name": name}))
    yield
    for name in MEMBERS:
        unregister_research_provider(name)


class _Slow(FakeResearchProvider):
    polls_before_done = 10**6


@pytest.fixture
def slow_research() -> Iterator[None]:
    """Each member a run that is still going after the wait."""
    yield from as_research_members(_Slow)
