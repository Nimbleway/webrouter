"""The price policy over the shipped price list and real backends, their network calls replaced.

``deny`` must still leave a priced backend for an ``effort`` and a fallback for a depth, and ``flat:<usd>`` must
hold and charge its price against the per-call cap and the budget.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from tests.gateway.execution.conftest import SET, TEAM, WIDE, Rig, config, new_id

from web_router.registry import get_provider_class
from web_router.types import SearchRequest, SearchResponse, SearchResult
from web_router_gateway.execution import Call, Executed, ExecutionCode, ExecutionError, Grant
from web_router_gateway.providers import gateway_pool
from web_router_gateway.storage.models import budget_windows

FLAT = "flat:0.02"
POLICIES = [None, FLAT]
"""``None`` leaves the policy out of the configuration, so the default, ``deny``, applies."""
LITE = {"search_depth": "lite"}
STATED: dict[str, Any] = {"exa": {"cost_usd": 0.007, "cost_source": "reported"}}
"""The answers that state what they cost, by backend."""
Serve = Callable[..., Any]


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The backends called, in order: ``nimble`` fails with a 503, the others answer.

    ``parallel`` is the one whose default search has no price in the list.
    """
    log: list[str] = []

    async def fail(self: object, request: SearchRequest) -> SearchResponse:
        log.append("nimble")
        sent = httpx.Request("POST", "https://vendor.invalid")
        raise httpx.HTTPStatusError("503", request=sent, response=httpx.Response(503, request=sent))

    def answer(name: str) -> Callable[..., Any]:
        async def search(self: object, request: SearchRequest) -> SearchResponse:
            log.append(name)
            hit = SearchResult(url="https://a.example/x", title="t", content="c")
            return SearchResponse(provider=name, query=request.query, results=[hit], **STATED.get(name, {}))

        return search

    monkeypatch.setattr(get_provider_class("nimble"), "_asearch", fail)
    for name in ("linkup", "exa", "parallel"):
        monkeypatch.setattr(get_provider_class(name), "_asearch", answer(name))
    return log


@pytest.fixture
def serve(rig: Rig, calls: list[str]) -> Iterator[Serve]:
    """Run one search over a Gateway holding made-up keys for ``vendors``, under the ``unpriced`` policy."""
    pools = []

    async def run(params: dict[str, Any], *vendors: str, unpriced: str | None = None, **options: Any) -> Executed:
        keys = [{"id": name, "vendor": name, "values": {"api_key": f"env:{name.upper()}"}} for name in vendors]
        budgets = [{"limit_usd": options.get("limit", 1.0), "period": "day"}]
        gateway = config(
            teams=[{"id": TEAM, "budgets": budgets}],
            credentials=keys,
            credential_sets=[{"id": SET, "members": list(vendors)}],
            **({"policy": {"default": {"unpriced": unpriced}}} if unpriced else {}),
        )
        pools.append(gateway_pool(gateway, {name.upper(): f"made-up-{name}" for name in vendors}))
        rig.pool, own = pools[-1], rig.pool
        try:
            grant = Grant(SET, max_cost_micros=options.get("cap"))
            executor = rig.executor(gateway, grants=lambda _: grant)
            return await executor.run(WIDE, Call("search", {"query": "q", **params}, "auto"), request_id=new_id())
        finally:
            rig.pool = own

    yield run
    for pool in pools:
        pool.close()


def spent(rig: Rig) -> tuple[int, int]:
    """What the team's budget window has spent and still holds, in micro-dollars."""
    with rig.engine.connect() as connection, connection.begin():
        columns = budget_windows.c.spent_micros, budget_windows.c.reserved_micros
        return tuple(connection.execute(select(*columns).where(budget_windows.c.hard)).one())  # type: ignore[return-value]


async def refusal(serve: Serve, *args: Any, **options: Any) -> ExecutionCode:
    with pytest.raises(ExecutionError) as caught:
        await serve(*args, **options)
    return caught.value.code


@pytest.mark.parametrize("unpriced", POLICIES)
@pytest.mark.parametrize(("effort", "micros"), [("low", 5_000), ("max", 50_000)])
async def test_an_effort_reaches_a_backend_that_takes_it_and_is_charged_its_tier(
    rig: Rig, serve: Serve, calls: list[str], unpriced: str | None, effort: str, micros: int
) -> None:
    served = await serve({"effort": effort}, "nimble", "linkup", unpriced=unpriced)
    assert (served.response.provider, calls) == ("linkup", ["linkup"])
    assert spent(rig) == (micros, 0)


@pytest.mark.parametrize("unpriced", POLICIES)
async def test_a_lite_search_falls_back_from_a_failing_backend(
    rig: Rig, serve: Serve, calls: list[str], unpriced: str | None
) -> None:
    served = await serve(LITE, "nimble", "exa", unpriced=unpriced)
    assert (served.response.provider, calls) == ("exa", ["nimble", "exa"])
    assert spent(rig)[1] == 0


async def test_an_efforts_tier_price_is_held_to_the_budget_and_the_cap(serve: Serve, calls: list[str]) -> None:
    """Linkup's ``max`` is $0.05, ten times its default: neither limit may be judged at the default's price."""
    effort = {"effort": "max"}
    assert await refusal(serve, effort, "linkup", limit=0.04) is ExecutionCode.BUDGET_EXCEEDED
    assert await refusal(serve, effort, "linkup", cap=40_000) is ExecutionCode.COST_CAP_EXCEEDED
    assert calls == []


async def test_a_backend_with_no_price_is_never_called_by_default(serve: Serve, calls: list[str]) -> None:
    assert await refusal(serve, LITE, "nimble", "parallel") is ExecutionCode.PROVIDER_ERROR
    assert await refusal(serve, {}, "parallel") is ExecutionCode.UNPRICED_DENIED
    assert calls == ["nimble"]


@pytest.mark.parametrize(
    ("vendor", "params", "micros"),
    [("parallel", {}, 20_000), ("exa", {"provider_options": {"type": "deep"}}, 7_000)],
    ids=["no stated cost", "stated cost"],
)
async def test_a_flat_price_runs_an_unpriced_call_and_is_charged_unless_the_answer_states_its_cost(
    rig: Rig, serve: Serve, calls: list[str], vendor: str, params: dict[str, Any], micros: int
) -> None:
    await serve(params, vendor, unpriced=FLAT)
    assert calls == [vendor] and spent(rig) == (micros, 0)


async def test_a_failed_attempt_on_a_backend_with_no_price_is_charged_the_flat_price(
    rig: Rig, serve: Serve, calls: list[str]
) -> None:
    code = await refusal(serve, {"provider_options": {"x": 1}}, "nimble", unpriced=FLAT)
    assert code is ExecutionCode.PROVIDER_ERROR and calls == ["nimble"]
    assert spent(rig) == (20_000, 0)


async def test_a_flat_price_never_passes_the_budget_or_the_cap(rig: Rig, serve: Serve, calls: list[str]) -> None:
    assert await refusal(serve, {}, "parallel", unpriced=FLAT, cap=19_999) is ExecutionCode.COST_CAP_EXCEEDED
    for _ in range(2):
        await serve({}, "parallel", unpriced=FLAT, limit=0.05)
    assert await refusal(serve, {}, "parallel", unpriced=FLAT, limit=0.05) is ExecutionCode.BUDGET_EXCEEDED
    assert calls == ["parallel", "parallel"] and spent(rig) == (40_000, 0)


async def test_unmetered_runs_past_a_cap_no_price_would_fit(serve: Serve, calls: list[str]) -> None:
    await serve({}, "parallel", unpriced="unmetered", cap=1)
    assert calls == ["parallel"]
