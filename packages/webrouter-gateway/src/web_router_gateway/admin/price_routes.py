"""The admin REST routes for price overrides, under ``/admin/v1/prices``.

Each calls the same operation the CLI runs and answers with every override in force and the version it makes.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy import Engine
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from web_router_gateway.admin import prices
from web_router_gateway.admin.bodies import as_amount, only, read_body
from web_router_gateway.admin.team_routes import ADMIN_V1

PRICES = f"{ADMIN_V1}/prices"
PUT_FIELDS = frozenset({"price_usd"})


def price_routes(engine: Engine) -> list[Route]:
    def run(work: Callable[..., Any]) -> Callable[[Request], Awaitable[JSONResponse]]:
        """An endpoint calling ``work(connection, *path values, *the body's price)`` in a thread."""

        async def endpoint(request: Request) -> JSONResponse:
            values = list(request.path_params.values())
            if request.method == "PUT":
                values.append(as_amount(only(await read_body(request), PUT_FIELDS).get("price_usd")))
            return JSONResponse(await run_in_threadpool(prices.in_transaction, engine, work, *values))

        return endpoint

    return [
        Route(PRICES, run(prices.list_prices), methods=["GET"]),
        Route(PRICES + "/{method}/{backend}", run(prices.set_price), methods=["PUT"]),
        Route(PRICES + "/{method}/{backend}", run(prices.clear_price), methods=["DELETE"]),
    ]
