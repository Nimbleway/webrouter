"""Price overrides over the admin REST API and the CLI: what each shows, what they refuse, and writes in turn."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import Engine, select
from starlette.testclient import TestClient
from tests.gateway.admin.audit_rows import audit_rows
from tests.gateway.admin.conftest import Cli
from tests.gateway.auth.conftest import bearer

from web_router.routing.price_snapshot import list_version
from web_router_gateway.admin import prices
from web_router_gateway.admin.app import build_admin_app
from web_router_gateway.admin.command import EXIT_REFUSED
from web_router_gateway.admin.price_routes import PRICES
from web_router_gateway.auth import KeyCache, create_admin_key
from web_router_gateway.execution.constants import OPERATIONS
from web_router_gateway.storage.models import price_overrides

HELD = 0.3  # long enough for the other writer to reach the lock and wait on it


@pytest.fixture
def admin(engine: Engine, cache: KeyCache) -> Iterator[TestClient]:
    token = create_admin_key(engine, actor="operator").token
    with TestClient(build_admin_app(engine, cache), headers={"Authorization": bearer(token)}) as client:
        yield client


def shown(edits: int, *items: tuple[str, str, str]) -> dict[str, Any]:
    version = f"{list_version()}.{edits}" if edits else list_version()
    fields = ("method", "backend", "price_usd")
    return {"version": version, "items": [dict(zip(fields, item, strict=True)) for item in items]}


def test_prices_are_set_replaced_and_cleared_each_under_a_version_of_its_own(admin: TestClient) -> None:
    assert admin.get(PRICES).json() == shown(0)
    exa, answer = ("search", "exa", "0.004"), ("answer", "exa", "0")
    assert admin.put(f"{PRICES}/search/exa", json={"price_usd": 0.02}).json() == shown(1, ("search", "exa", "0.02"))
    assert admin.put(f"{PRICES}/search/exa", json={"price_usd": "0.0040"}).json() == shown(2, exa)
    assert admin.put(f"{PRICES}/answer/exa", json={"price_usd": 0}).json() == shown(3, answer, exa)
    assert admin.delete(f"{PRICES}/search/exa").json() == shown(4, answer)
    assert admin.get(PRICES).json() == shown(4, answer)


def test_every_price_kept_is_shown_in_full(engine: Engine) -> None:
    for usd, kept in [("1e-10", "0.0000000001"), ("1000", "1000"), ("-0", "0"), ("1.50", "1.5")]:
        assert prices.set_price(engine, "search", "exa", usd)["items"][0]["price_usd"] == kept


@pytest.mark.parametrize("usd", ["-0.01", "1000.01", "1e-11", "NaN", "s3cret", "1e999999999", "0_004"])
def test_a_price_that_is_not_one_is_refused_and_not_repeated(admin: TestClient, usd: str) -> None:
    refused = admin.put(f"{PRICES}/search/exa", json={"price_usd": usd})
    assert refused.status_code == 422 and "s3cret" not in refused.text
    assert admin.get(PRICES).json() == shown(0)


@pytest.mark.parametrize(
    "path",
    [
        "research/exa",
        "search/s3cret",
        "search/auto",
        "extract/liteparse",
        "extract/brave",
        "answer/tavily",
        "live_data/exa",
    ],
)
def test_a_method_or_backend_no_call_is_priced_by_is_refused(admin: TestClient, path: str) -> None:
    for refused in (admin.put(f"{PRICES}/{path}", json={"price_usd": 1}), admin.delete(f"{PRICES}/{path}")):
        assert refused.status_code == 422 and "s3cret" not in refused.text
    assert admin.get(PRICES).json() == shown(0)


def test_an_unknown_field_is_refused(admin: TestClient) -> None:
    assert admin.put(f"{PRICES}/search/exa", json={"price_usd": 1, "mode": "deep"}).status_code == 422


def test_the_routes_need_an_admin_key(admin: TestClient) -> None:
    assert admin.get(PRICES, headers={"Authorization": ""}).status_code == 401


def test_every_method_the_gateway_serves_can_be_priced() -> None:
    assert set(prices.BACKENDS) == set(OPERATIONS)


def test_an_edit_waits_for_the_one_before_it_to_commit(engine: Engine) -> None:
    """Otherwise a call could read the later row alone, and its version would come to name other prices."""
    later = threading.Thread(target=prices.set_price, args=(engine, "search", "exa", "0.02"))
    with engine.begin() as connection:
        prices.set_price(connection, "search", "linkup", "0.01")
        later.start()
        time.sleep(HELD)
        assert later.is_alive(), "the second edit did not wait for the first"
    later.join(5)
    with engine.connect() as connection:
        rows = connection.execute(select(price_overrides.c.backend).order_by(price_overrides.c.id)).scalars()
        assert list(rows) == ["linkup", "exa"]


def recorded(engine: Engine) -> list[tuple[Any, ...]]:
    fields = ("actor_kind", "actor_name", "action", "target", "delta", "outcome")
    return [tuple(row[field] for field in fields) for row in audit_rows(engine)]


def test_a_price_changed_over_rest_is_recorded_as_it_was_kept(admin: TestClient, engine: Engine) -> None:
    admin.put(f"{PRICES}/search/exa", json={"price_usd": "0.004" + "0" * 900})
    admin.delete(f"{PRICES}/search/exa")
    admin.put(f"{PRICES}/search/s3cret", json={"price_usd": "s3cret"})
    admin.get(PRICES)
    who = ("admin", "operator")
    assert recorded(engine) == [
        (*who, "price.set", "exa", {"method": "search", "price_usd": "0.004"}, "done"),
        (*who, "price.clear", "exa", {"method": "search"}, "done"),
        (*who, "price.set", None, {}, "invalid_request"),
    ]


def test_a_price_changed_from_the_cli_is_recorded(cli: Cli) -> None:
    cli("admin", "prices", "set", "search", "exa", "0.004")
    cli("admin", "prices", "clear", "search", "exa")
    cli("admin", "prices", "list")
    with cli.store() as store:
        assert recorded(store.engine) == [
            ("cli", "operator", "price.set", "exa", {"method": "search", "price_usd": "0.004"}, "done"),
            ("cli", "operator", "price.clear", "exa", {"method": "search"}, "done"),
        ]


def test_an_operator_prices_a_backend_from_the_cli(cli: Cli) -> None:
    code, out, _ = cli("admin", "prices", "set", "search", "exa", "0.004")
    assert code == 0 and json.loads(out) == shown(1, ("search", "exa", "0.004"))
    refused = cli("admin", "prices", "set", "search", "exa", "s3cret")
    assert refused[0] == EXIT_REFUSED and "0 to 1000" in refused[2] and "s3cret" not in refused[2]
    assert json.loads(cli("admin", "prices", "list")[1]) == shown(1, ("search", "exa", "0.004"))
    assert json.loads(cli("admin", "prices", "clear", "search", "exa")[1]) == shown(2)
