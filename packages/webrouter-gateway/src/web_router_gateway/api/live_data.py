"""The live data catalogue: ``GET /v1/live_data/sources`` and ``GET /v1/live_data/sources/{name}``.

Each names the backend it reads, which the key's grant must allow for ``live_data``; the grant is checked, then the
limiter admits the read, before any backend is asked. A read is not billed and holds no budget. ``raw`` is left out
unless ``include_raw=true`` and nothing failed, and neither a backend's failure (502) nor a part of it that did not
answer carries the backend's own words. A read a stop cuts off answers 503 ``gateway_stopping``, as a run does.
"""

from __future__ import annotations

import asyncio
import functools
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from web_router import AsyncWebRouter, ProviderError
from web_router.exceptions_live_data import LiveDataSourceNotFoundError
from web_router_gateway.api import constants as c
from web_router_gateway.api.bodies import LIVE_DATA_PROVIDER_DESCRIPTION, check_live_data_backend, errors_of
from web_router_gateway.api.refusals import unserved
from web_router_gateway.api.registry import UNSERVED, ApiCode, ApiError
from web_router_gateway.api.routes import NO_STORE_HEADERS, REQUEST_ID, _principal, error_response, stopped
from web_router_gateway.auth import Principal
from web_router_gateway.execution import Call, Executor, Grants
from web_router_gateway.execution.constants import LIVE_DATA
from web_router_gateway.execution.errors import ExecutionCode, ExecutionError
from web_router_gateway.execution.masking import masked
from web_router_gateway.limits import Limiter

SOURCES_PATH = c.API_PREFIX + "/live_data/sources"
SOURCE_PATH = SOURCES_PATH + "/{name}"
SOURCE_ROUTE = SOURCES_PATH + "/{name:path}"
"""The route of :data:`SOURCE_PATH`: a source's name may hold a slash (``owner/actor``)."""
RAW: Any = {c.RAW_FIELD: True, "sources": {"__all__": {c.RAW_FIELD}}}
"""What a read leaves out unless asked: the page's ``raw`` and each source's."""


class SourceQuery(BaseModel):
    """The query string of a source read: the backend to ask, and whether to keep ``raw``."""

    model_config = ConfigDict(extra="forbid")

    provider: str = Field(min_length=1, description=LIVE_DATA_PROVIDER_DESCRIPTION)
    include_raw: bool = Field(
        default=False,
        description="Return the backend's untouched payloads in 'raw'. Left out by default, and from any response"
        " where a backend did not answer.",
    )


class SourcesQuery(SourceQuery):
    """The query string of a catalogue page: :class:`SourceQuery`, plus keywords and paging."""

    query: str | None = Field(default=None, min_length=1, description="Keywords to match sources by.")
    limit: int | None = Field(default=None, ge=1, le=c.MAX_SOURCES_PAGE, description="Sources per page.")
    offset: int | None = Field(default=None, ge=0, description="Sources to skip.")


Read = Callable[..., Awaitable[BaseModel]]
"""A read of ``router`` for ``query`` and ``request``, each passed by name but ``router``."""
Lookup = Callable[[AsyncWebRouter], Awaitable[BaseModel]]


def discovery_routes(executor: Executor, grants: Grants, limiter: Limiter) -> list[Route]:
    """The two catalogue routes, on routers leased from ``executor`` under ``grants`` and admitted by ``limiter``."""

    async def page(router: AsyncWebRouter, query: Any, request: Request) -> BaseModel:
        options = query.model_dump(include={"query", "limit", "offset"})
        listed: BaseModel = await router.live_data_sources(provider=query.provider, **options)
        return listed

    async def one(router: AsyncWebRouter, query: Any, request: Request) -> BaseModel:
        name = request.path_params["name"]
        if not name:
            raise ApiError(ApiCode.INVALID_REQUEST, c.MSG_BAD_QUERY)
        described: BaseModel = await router.live_data_source(name, provider=query.provider)
        return described

    return [
        Route(SOURCES_PATH, _handler(executor, grants, limiter, SourcesQuery, page), methods=["GET"]),
        Route(SOURCE_ROUTE, _handler(executor, grants, limiter, SourceQuery, one), methods=["GET"]),
    ]


def _handler(
    executor: Executor, grants: Grants, limiter: Limiter, model: type[SourceQuery], read: Read
) -> Callable[[Request], Awaitable[Response]]:
    async def handle(request: Request) -> Response:
        request_id = uuid.uuid4().hex
        try:
            query = _query(model, request)
            lookup = functools.partial(read, query=query, request=request)
            found = await read_catalogue(executor, grants, limiter, _principal(request), query.provider, lookup)
            return JSONResponse(
                shown(found, include_raw=query.include_raw), headers={**NO_STORE_HEADERS, REQUEST_ID: request_id}
            )
        except Exception as error:  # every refusal is rendered by the registry
            return error_response(error, request_id)
        except asyncio.CancelledError as cancel:  # as on a run: only a stop past its grace is answered
            return stopped(cancel, request_id, c.MSG_STOPPING_READ)

    handle.__name__ = f"get_{model.__name__.lower()}"
    return handle


async def read_catalogue(
    executor: Executor, grants: Grants, limiter: Limiter, principal: Principal, provider: str, lookup: Lookup
) -> BaseModel:
    """What ``lookup`` reads from ``provider``'s catalogue for ``principal``, masked: the grant checked, then the
    read admitted, before any backend is asked; a backend's failure, or a part of it that did not answer, never in
    its own words."""
    check_live_data_backend(provider)
    grant = grants(principal)
    grant.check(LIVE_DATA, provider)
    async with limiter.admit(principal), executor.lease(grant) as router:
        try:
            found = await lookup(router)
        except LiveDataSourceNotFoundError:  # the caller's mistake, which the registry words as a 400
            raise
        except UNSERVED as error:
            raise unserved(error, Call(LIVE_DATA, {}, provider)) from error
        except ProviderError as error:  # its message can quote the backend's answer
            raise ExecutionError(ExecutionCode.PROVIDER_ERROR) from error
        found = await asyncio.to_thread(masked, found, router)
    if failed := getattr(found, c.FAILURES_FIELD, None):
        found = found.model_copy(update={c.FAILURES_FIELD: dict.fromkeys(failed, c.MSG_PART_UNANSWERED)})
    return found


def shown(found: BaseModel, *, include_raw: bool) -> dict[str, Any]:
    """``found`` as a read answers it: ``raw`` only when asked for and nothing failed, and no backend's own words
    on a part that did not answer."""
    failed = getattr(found, c.FAILURES_FIELD, None)
    body: dict[str, Any] = found.model_dump(mode="json", exclude=None if include_raw and not failed else RAW)
    return body


def _query(model: type[SourceQuery], request: Request) -> SourceQuery:
    """The query string, checked: each name given once, none the route does not take."""
    params = request.query_params
    if any(len(params.getlist(name)) > 1 for name in params):
        raise ApiError(ApiCode.INVALID_REQUEST, c.MSG_QUERY_TWICE)
    try:
        query = model.model_validate(dict(params))
    except ValidationError as error:
        raise ApiError(ApiCode.INVALID_REQUEST, c.MSG_BAD_QUERY, {"errors": errors_of(error)}) from None
    return query
