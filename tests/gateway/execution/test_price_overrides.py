"""An operator's stored prices on real calls: what each is held and charged at, and which prices its records name.

The list prices ``linkup`` at $0.005 a search, ``exa`` at $0.017, and gives ``parallel``'s default search no price.
"""

from __future__ import annotations

import functools
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import Engine, insert, select, update
from tests.gateway.execution.conftest import WIDE, Rig, new_id, prices, search
from tests.gateway.execution.test_price_policy import Serve, calls, refusal, serve, spent

from web_router.registry import get_provider_class
from web_router.routing import PriceSnapshot
from web_router.routing.price_snapshot import list_version
from web_router_gateway.admin.prices import clear_price, in_transaction, set_price
from web_router_gateway.execution import ExecutionCode
from web_router_gateway.execution.prices import stored_prices
from web_router_gateway.storage.events.clean import identifier
from web_router_gateway.storage.models import budget_reservations, price_overrides, spend_events

__all__ = ["calls", "serve"]


def charge(engine: Engine, backend: str, usd: str) -> None:
    in_transaction(engine, set_price, "search", backend, usd)


@pytest.fixture
def priced(rig: Rig, serve: Serve) -> Serve:
    """``serve`` at the stored prices, as ``up`` runs calls."""
    return functools.partial(serve, prices=functools.partial(stored_prices, rig.engine))


def events(engine: Engine) -> list[tuple[str | None, int]]:
    """Each spend event's price version and charge, oldest first."""
    query = select(spend_events.c.price_version, spend_events.c.amount_micros).order_by(spend_events.c.occurred_at_ms)
    with engine.connect() as connection:
        return [tuple(row) for row in connection.execute(query)]


@pytest.mark.parametrize(("usd", "micros"), [("0.004", 4_000), ("0.02", 20_000), ("0", 0)])
async def test_a_discount_a_surcharge_and_a_zero_replace_the_list_price(
    rig: Rig, priced: Serve, usd: str, micros: int
) -> None:
    charge(rig.engine, "linkup", usd)
    await priced({}, "linkup")
    assert spent(rig) == (micros, 0)
    assert events(rig.engine) == [(f"{list_version()}.1", micros)]


async def test_with_no_override_calls_run_at_the_list_price_under_its_version(rig: Rig, priced: Serve) -> None:
    await priced({}, "linkup")
    assert events(rig.engine) == [(list_version(), 5_000)]


async def test_a_dearer_mode_stays_at_its_list_price(rig: Rig, priced: Serve) -> None:
    charge(rig.engine, "linkup", "0.004")
    await priced({"effort": "max"}, "linkup")
    assert spent(rig) == (50_000, 0)


async def test_an_override_prices_what_the_list_does_not_until_it_is_cleared(rig: Rig, priced: Serve) -> None:
    charge(rig.engine, "parallel", "0.003")
    await priced({}, "parallel")
    assert spent(rig) == (3_000, 0)
    in_transaction(rig.engine, clear_price, "search", "parallel")
    assert await refusal(priced, {}, "parallel") is ExecutionCode.UNPRICED_DENIED


async def test_a_cost_the_answer_states_is_charged_and_the_override_only_held(
    rig: Rig, priced: Serve, calls: list[str]
) -> None:
    charge(rig.engine, "exa", "0.5")
    await priced({}, "exa")
    assert calls == ["exa"] and events(rig.engine) == [(f"{list_version()}.1", 7_000)]
    with rig.engine.connect() as connection:
        assert connection.execute(select(budget_reservations.c.amount_micros)).scalar_one() == 500_000


async def test_an_override_can_take_a_call_past_its_cap_or_its_budget(
    rig: Rig, priced: Serve, calls: list[str]
) -> None:
    await priced({}, "linkup", cap=5_000, limit=0.01)
    charge(rig.engine, "linkup", "0.006")
    assert await refusal(priced, {}, "linkup", cap=5_000, limit=0.01) is ExecutionCode.COST_CAP_EXCEEDED
    assert await refusal(priced, {}, "linkup", limit=0.01) is ExecutionCode.BUDGET_EXCEEDED
    assert calls == ["linkup"]


async def test_an_edit_during_a_call_leaves_it_and_its_fallback_at_the_old_prices(
    rig: Rig, priced: Serve, calls: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """``nimble`` fails after the operator has raised ``linkup``'s price: the fallback was planned before that."""
    charge(rig.engine, "nimble", "0.001")
    charge(rig.engine, "linkup", "0.004")
    failing: Callable[..., Any] = get_provider_class("nimble")._asearch

    async def edited_meanwhile(self: Any, request: Any) -> Any:
        charge(rig.engine, "linkup", "0.03")
        return await failing(self, request)

    monkeypatch.setattr(get_provider_class("nimble"), "_asearch", edited_meanwhile)
    await priced({}, "nimble", "linkup")
    assert calls == ["nimble", "linkup"]
    with rig.engine.connect() as connection:
        held = connection.execute(select(budget_reservations.c.amount_micros, budget_reservations.c.price_version))
        assert sorted(map(tuple, held)) == [(1_000, f"{list_version()}.2"), (4_000, f"{list_version()}.2")]
    before = events(rig.engine)
    assert {version for version, _ in before} == {f"{list_version()}.2"} and before[-1][1] == 4_000
    await priced({}, "linkup")
    assert events(rig.engine) == [*before, (f"{list_version()}.3", 30_000)]


async def test_a_store_that_cannot_give_the_prices_refuses_the_call_unsent(
    rig: Rig, priced: Serve, calls: list[str]
) -> None:
    price_overrides.drop(rig.engine)
    assert await refusal(priced, {}, "linkup") is ExecutionCode.BUDGET_STORE_UNAVAILABLE
    assert calls == [] and events(rig.engine) == []


async def test_a_call_reads_the_prices_once_and_off_the_event_loop(rig: Rig) -> None:
    readers: list[threading.Thread] = []

    def read() -> PriceSnapshot:
        readers.append(threading.current_thread())
        return prices()

    await rig.executor(prices=read).run(WIDE, search("once"), request_id=new_id())
    assert len(readers) == 1 and readers[0] is not threading.main_thread()


def test_the_newest_of_thousands_of_edits_is_in_force(rig: Rig) -> None:
    now = datetime.now(UTC)
    rows = [
        {"method": "search", "backend": f"b{n % 7}", "price_usd": f"0.{n:04}", "created_at": now}
        for n in range(1, 5_000)
    ]
    rows[-1] |= {"price_usd": None}  # n = 4999, so b1 ends cleared
    with rig.engine.begin() as connection:
        connection.execute(insert(price_overrides), rows)
    snapshot = stored_prices(rig.engine)
    assert snapshot.version == f"{list_version()}.4999"
    newest = {("search", f"b{n % 7}", None): float(f"0.{n:04}") for n in range(4_992, 4_999)}
    del newest["search", "b1", None]
    assert snapshot.overrides == newest


def test_the_longest_version_is_one_the_event_store_takes(rig: Rig) -> None:
    charge(rig.engine, "linkup", "0.004")
    with rig.engine.begin() as connection:
        connection.execute(update(price_overrides).values(id=2**63 - 1))
    version = stored_prices(rig.engine).version
    assert version == f"{list_version()}.{2**63 - 1}" and identifier(version, "price_version") == version
