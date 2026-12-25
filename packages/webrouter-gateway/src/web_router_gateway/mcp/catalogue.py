"""The live data catalogue as MCP tools: ``live_data_sources`` lists a vendor's sources, ``live_data_source`` describes
one.

Each is REST's catalogue read (:func:`~web_router_gateway.api.live_data.read_catalogue`): the key's grant must allow
``live_data`` on the vendor named, the limiter admits the read, and nothing is billed or held. The answer is the
library's shaped one, its payload kept for ``fetch_raw`` under a handle.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Annotated, Any

from mcp.types import Tool
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from web_router import AsyncWebRouter
from web_router.constants_live_data import MCP_TOOL_LIVE_DATA_SOURCE, MCP_TOOL_LIVE_DATA_SOURCES
from web_router.mcp.shaping import result_budget
from web_router.mcp.shaping_live_data import shape_live_data_source, shape_live_data_sources
from web_router_gateway.api import constants as c
from web_router_gateway.api.bodies import errors_of
from web_router_gateway.api.live_data import SourcesQuery, read_catalogue
from web_router_gateway.api.registry import ApiCode, ApiError
from web_router_gateway.auth import Principal
from web_router_gateway.execution import Executor, Grants
from web_router_gateway.limits import Limiter
from web_router_gateway.mcp import constants as m
from web_router_gateway.mcp.handles import KeyHandles
from web_router_gateway.mcp.raw import FETCH_RAW_TAIL, repoint, tail

_REST = SourcesQuery.model_fields


class SourcesArgs(BaseModel):
    """``live_data_sources``'s arguments: REST's catalogue page query, less ``include_raw``."""

    model_config = ConfigDict(extra="forbid")

    provider: Annotated[str, _REST[c.PROVIDER_FIELD]]
    query: Annotated[str | None, _REST["query"]] = None
    limit: Annotated[int | None, _REST["limit"]] = None
    offset: Annotated[int | None, _REST["offset"]] = None


class SourceArgs(BaseModel):
    """``live_data_source``'s arguments: the source's name and its vendor."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, description="The source's name, as live_data_sources lists it.")
    provider: Annotated[str, _REST[c.PROVIDER_FIELD]]


ARGS: dict[str, type[SourcesArgs] | type[SourceArgs]] = {
    MCP_TOOL_LIVE_DATA_SOURCES: SourcesArgs,
    MCP_TOOL_LIVE_DATA_SOURCE: SourceArgs,
}


def catalogue_tools() -> list[Tool]:
    """The two catalogue tools, for a key whose grant allows ``live_data``."""
    return [
        Tool(name=name, description=m.DESCRIPTIONS[name], input_schema=model.model_json_schema())
        for name, model in ARGS.items()
    ]


async def read(
    executor: Executor,
    grants: Grants,
    limiter: Limiter,
    handles: KeyHandles,
    principal: Principal,
    name: str,
    arguments: Mapping[str, Any],
) -> dict[str, Any]:
    """Tool ``name``'s shaped answer for ``principal``, its payload kept under a handle when small enough."""
    try:
        args = ARGS[name].model_validate(arguments)
    except ValidationError as error:
        raise ApiError(ApiCode.INVALID_REQUEST, c.MSG_BAD_FIELDS, {"errors": errors_of(error)}) from None

    async def lookup(router: AsyncWebRouter) -> BaseModel:
        if isinstance(args, SourceArgs):
            described: BaseModel = await router.live_data_source(args.name, provider=args.provider)
            return described
        listed: BaseModel = await router.live_data_sources(**args.model_dump())
        return listed

    found: Any = await read_catalogue(executor, grants, limiter, principal, args.provider, lookup)
    failed = getattr(found, c.FAILURES_FIELD, None)  # as on REST: no payload once a part did not answer
    record = handles.add(principal.kid, name, None if failed else found.raw)
    ending = tail(record, "withheld" if failed else None, found.raw)
    shape = shape_live_data_source if isinstance(args, SourceArgs) else shape_live_data_sources
    budget = max(result_budget(name) - len(ending) + len(FETCH_RAW_TAIL), 1)
    payload: dict[str, Any] = await asyncio.to_thread(shape, found, record.handle, budget=budget)  # off the loop
    repoint(payload, record, ending)
    return payload
