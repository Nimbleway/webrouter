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
from web_router_gateway.api.targets import check_urls, named_urls
from web_router_gateway.auth import Principal
from web_router_gateway.config.schema_policy import PolicyRule
from web_router_gateway.execution import Call, Executed, Executor, Grants
from web_router_gateway.execution.constants import LIVE_DATA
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
        urls = named_urls(call.params)
        if urls:
            await asyncio.to_thread(check_urls, urls, rule)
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


def unkept(method: str, response: Any) -> str | None:
    """Why no transport hands back ``response``'s raw payload: ``failed`` or ``withheld``; ``None`` when one may."""
    if has_failures(response):
        return "failed"
    if method != LIVE_DATA:
        return None
    return "withheld" if withheld(response.model_dump(mode="json", include={c.EXTRA_FIELD, c.DOCUMENT_FIELD})) else None


def reported(method: str, response: Any) -> bool:
    """Whether a live data answer lists a failed input in ``extra``, which MCP's shaped result leaves out."""
    return method == LIVE_DATA and bool(response.extra.get(c.ERRORS_FIELD))


def withheld(value: Any) -> bool:
    """Whether ``value``, part of a live data answer's ``extra`` or ``document``, held a backend's own words; each
    is replaced in ``value``, which REST then sends."""
    found = False
    pairs = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ()
    for key, inner in list(pairs):
        if key in c.BACKEND_WORDS:
            if inner:  # an empty value says nothing; a list stays a list, so the answer keeps its schema
                value[key], found = [c.MSG_WITHHELD] if isinstance(inner, list) else c.MSG_WITHHELD, True
        elif key != c.INPUT_FIELD:  # a failed input's echo is the caller's own
            found = withheld(inner) or found
    return found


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
