"""A search ordered by any router WebRouter ships is a hit when the same call is made again, unless it set an option."""

from __future__ import annotations

from typing import Any

import pytest

from tests._search_index_fakes import Sent, sent_fixture  # noqa: F401  real adapters, on a stub transport
from tests.cache._routers import Build, Q, of
from tests.routing_plugin_helpers import NAME, entry, installed_fixture  # noqa: F401
from tests.routing_remote_helpers import config, running
from web_router.routing import DeciderReply, DeciderRouter
from web_router.routing.optimize_for import OptimizeForRouter

pytestmark = pytest.mark.filterwarnings("ignore:WebRouter:RuntimeWarning")  # the sync router, run by async tests
CHAIN = ["exa:exa-instant", "exa", "tavily", "nimble"]
"""``auto``'s members, one of them listed in a vendor mode."""


@pytest.fixture(autouse=True)
def _patient(monkeypatch: pytest.MonkeyPatch) -> None:
    """A router has 50 ms to answer, which a busy machine can use up; none is timed here."""
    monkeypatch.setattr("web_router.routing._forms.ROUTER_TIMEOUT_S", 30.0)


class LastOption:
    """A decider that ranks the last backend it is offered first."""

    def decide(self, question: Any) -> DeciderReply:
        return DeciderReply(ranked=[[*question.options][-1]])


ROUTERS: dict[str, dict[str, Any]] = {
    "no router": {},
    "data-driven": {"router": "data-driven", "route_tools": ["search"]},
    "data-driven, modes": {"router": "data-driven", "route_tools": ["search"], "route_modes": True},
    "cheap": {"router": OptimizeForRouter("cost")},
    "cheap, modes": {"router": OptimizeForRouter("cost", route_modes=True)},
    "fast, modes": {"router": OptimizeForRouter("speed", route_modes=True)},
    "accurate": {"router": OptimizeForRouter("quality")},
    "rules": {"router": "rules"},
    "fallback": {"router": "fallback", "router_config": {"routers": [OptimizeForRouter("cost")]}},
    "decider": {"router": DeciderRouter(LastOption())},
    "plugin": {"router": NAME},
}


@pytest.mark.parametrize("name", ROUTERS)
async def test_a_search_a_shipped_router_ordered_is_served_again(
    request: pytest.FixtureRequest, sent: Sent, build: Build, name: str
) -> None:
    if name == "plugin":  # the fixture hides every other installed router
        request.getfixturevalue("installed").append(entry(NAME, "tests.routing_plugin_helpers:Tiny"))
    router = build("auto", router={**ROUTERS[name], "provider_config": {"auto": {"chain": CHAIN}}})
    live = await of(router.search(Q))
    again = await of(router.search(Q))

    routed = name not in ("no router", "rules")  # rules picks a method for plan(), and never orders a search
    reason = live.decision.reason if live.decision is not None else "router_none"
    assert (not reason.startswith("router_")) == routed  # router_error, router_timeout: the static order ran instead
    assert (live.cache.status, again.cache.status, len(sent.calls)) == ("miss", "hit", 1)


async def test_a_search_a_remote_router_chose_the_options_of_is_not_stored(fake_provider: Any, build: Build) -> None:
    params = {"max_results": 1, "search_depth": "deep"}

    def decide(body: dict[str, Any]) -> dict[str, Any]:
        return {"schema": 1, "attempts": ["search:fake"], "params": {"search": params}}

    with running(decide) as server:
        remote = {"router": "remote", "router_config": config(server)}
        router = build("auto", router={**remote, "provider_config": {"auto": {"chain": ["fake"]}}})
        live = await of(router.search(Q))
        again = await of(router.search(Q))

    assert live.decision.params == params  # each an option the caller left open
    assert (live.cache.status, again.cache.status) == ("miss", "miss")
