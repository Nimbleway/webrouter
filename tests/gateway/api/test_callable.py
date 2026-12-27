"""What a grant says its key may call is exactly what a call may do: ``callable_methods`` and
``callable_backends`` follow the same rules as ``check``."""

from __future__ import annotations

import pytest

from web_router_gateway.api.backends import ServedGrant
from web_router_gateway.execution import ExecutionError, Grant
from web_router_gateway.execution.constants import OPERATIONS
from web_router_gateway.execution.grants import backend

ENTRIES = frozenset({"exa", "EXA", "search:exa", "tavily", "liteparse", "auto", "max", "vendor-a"})
GRANTS = [Grant("set", providers=ENTRIES), ServedGrant("set", providers=ENTRIES)]


def _callable(grant: Grant, name: str) -> bool:
    try:
        grant.check("search", name)
    except Exception:  # 403 outside the grant, 422 for a backend this Gateway never runs
        return False
    return True


@pytest.mark.parametrize("grant", GRANTS, ids=["grant", "served"])
def test_listed_backends_are_exactly_the_backends_a_call_may_reach(grant: Grant) -> None:
    listed = grant.callable_backends()
    assert listed is not None
    assert listed == {backend(name) for name in ENTRIES if _callable(grant, name)} - {"auto"}  # auto picks, names none


def test_a_served_grant_leaves_out_what_this_gateway_never_runs() -> None:
    assert "liteparse" in (GRANTS[0].callable_backends() or ())
    assert GRANTS[1].callable_backends() == {"exa", "tavily", "vendor-a"}


def test_an_unnarrowed_grant_lists_no_backends_and_methods_follow_check() -> None:
    grant = ServedGrant("set", methods=frozenset({"search", "live_data"}))
    assert grant.callable_backends() is None
    assert grant.callable_methods(OPERATIONS) == [one for one in OPERATIONS if one in {"search", "live_data"}]
    with pytest.raises(ExecutionError):
        grant.check("extract", "exa")
