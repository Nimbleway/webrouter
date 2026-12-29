"""One call as every transport makes it: the key's grant, its limits, its URL policy, then the executor.

REST and MCP both run a call through :func:`run_call`, so neither is a second way to bill or reach a vendor, and
both hand back the same answer: each per-URL failure's backend text replaced by one that names only its kind.
"""

from __future__ import annotations

import asyncio
import dataclasses
from typing import Any

from web_router_gateway.api import constants as c
from web_router_gateway.api.refusals import unserved
from web_router_gateway.api.registry import UNSERVED
from web_router_gateway.api.targets import check_named
from web_router_gateway.auth import Principal
from web_router_gateway.config.schema_policy import PolicyRule
from web_router_gateway.execution import Call, Executed, Executor, Grants
from web_router_gateway.limits import Limiter


async def run_call(
    executor: Executor,
    grants: Grants,
    rule: PolicyRule,
    limiter: Limiter,
    principal: Principal,
    call: Call,
    request_id: str,
    retry_key: str | None,
) -> Executed:
    """Run ``call`` for ``principal``: refused by its grant or limits before any URL is resolved or vendor called."""
    grants(principal).check(call.method, call.provider)
    async with limiter.admit(principal):
        if call.params.get(c.URLS_FIELD) or call.params.get(c.INPUTS_FIELD):
            await asyncio.to_thread(check_named, call.params, rule)
        try:
            executed = await executor.run(principal, call, request_id=request_id, retry_key=retry_key)
        except UNSERVED as error:
            raise unserved(error, call) from error
    if not has_failures(executed.response):
        return executed
    return dataclasses.replace(executed, response=_scrubbed(executed.response))


def has_failures(response: Any) -> bool:
    """Whether ``response`` lost a URL; such a response never hands back its backends' raw payload."""
    return bool(getattr(response, c.FAILURES_FIELD, None))


def cut_off_at_stop(cancel: BaseException | None) -> bool:
    """Whether ``cancel``, or a cancel it interrupted (the exit cancels a call still giving back its hold), is a
    stop's cut-off."""
    while cancel is not None:
        if isinstance(cancel, asyncio.CancelledError) and cancel.args == (c.CUT_OFF_AT_STOP,):
            return True
        cancel = cancel.__context__
    return False


def _scrubbed(response: Any) -> Any:
    failures = getattr(response, c.FAILURES_FIELD)
    kept = [one.model_copy(update={c.ERROR_FIELD: c.MSG_FAILURE.format(kind=one.kind)}) for one in failures]
    return response.model_copy(update={c.FAILURES_FIELD: kept})
