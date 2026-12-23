"""The REST data-plane routes: ``POST /v1/search``, ``/v1/extract``, ``/v1/answer`` and ``/v1/live_data``.

Each route reads one JSON body, checks it against its method's body model, checks every URL it names (an extract's
``urls``, a live data run's URL inputs) against the key's URL policy, and hands the call to the :class:`Executor`.
Success answers with the library's response model, ``raw`` left out unless the body asked for it, and the usage
headers. A live data answer's ``extra`` keeps each failed input's ``error_code`` and ``input``, but neither it nor the
page's ``document`` keeps the backend's own words, which no ``include_raw`` brings back: ``raw`` is dropped from
such an answer. Any refusal answers with the registry's error body. Every answer carries ``X-WebRouter-Request-Id``
and is never cached.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from web_router_gateway.api import constants as c
from web_router_gateway.api.bodies import Parsed, parse
from web_router_gateway.api.registry import ApiCode, ApiError, failure_of
from web_router_gateway.api.targets import check_urls, named_urls
from web_router_gateway.auth import AuthCode, AuthError, Principal
from web_router_gateway.body import BodyRefused, json_object
from web_router_gateway.config.schema_policy import PolicyRule
from web_router_gateway.errors import NO_STORE, REQUEST_ID_HEADER
from web_router_gateway.execution import Executed, Executor, Grants
from web_router_gateway.execution.constants import LIVE_DATA
from web_router_gateway.limits import Limiter

METHODS = ("search", "extract", "answer", "live_data")
"""The calls this transport serves, in the order the OpenAPI document lists them."""

REQUEST_ID = REQUEST_ID_HEADER.decode()
"""The response header naming the request, as the key middleware spells it."""

NO_STORE_HEADERS = {NO_STORE[0].decode(): NO_STORE[1].decode()}

Handler = Callable[[Request], Awaitable[Response]]


def operation_routes(executor: Executor, grants: Grants, rule: PolicyRule, limiter: Limiter) -> list[Route]:
    """One ``POST`` route per method in :data:`METHODS`, served by ``executor`` under URL policy ``rule``.

    ``grants`` must be the executor's own: each route checks the key's grant before it resolves any URL, so a key
    that may not make the call learns nothing about the URLs it sent. ``limiter`` then admits the call, or refuses
    it with 429 before any URL is resolved or any provider is called.
    """
    return [
        Route(
            c.OPERATION_PATH.format(method=method), _handler(executor, grants, rule, limiter, method), methods=["POST"]
        )
        for method in METHODS
    ]


def _handler(executor: Executor, grants: Grants, rule: PolicyRule, limiter: Limiter, method: str) -> Handler:
    async def handle(request: Request) -> Response:
        request_id = uuid.uuid4().hex
        try:
            parsed = parse(method, await _body(request))
            principal, retry_key = _principal(request), _retry_key(request)
            grants(principal).check(method, parsed.call.provider)
            async with limiter.admit(principal):
                urls = named_urls(parsed.call.params)
                if urls:
                    await asyncio.to_thread(check_urls, urls, rule)
                executed = await executor.run(principal, parsed.call, request_id=request_id, retry_key=retry_key)
            return _success(executed, parsed, request_id)
        except Exception as error:  # every refusal is rendered by the registry, never as a stack trace
            return error_response(error, request_id)
        except asyncio.CancelledError as cancel:  # a caller that hangs up cancels nothing; a stop past its grace does
            return stopped(cancel, request_id, c.MSG_STOPPING)

    handle.__name__ = f"post_{method}"
    return handle


def stopped(cancel: asyncio.CancelledError, request_id: str, message: str) -> JSONResponse:
    """A stop's cut-off answered as ``gateway_stopping`` with ``message``; any other cancel is raised again."""
    if not _cut_off_at_stop(cancel):
        raise cancel
    return error_response(ApiError(ApiCode.GATEWAY_STOPPING, message), request_id)


def _cut_off_at_stop(cancel: BaseException | None) -> bool:
    """Whether ``cancel``, or a cancel it interrupted (the exit cancels a call still giving back its hold), is a
    stop's cut-off."""
    while cancel is not None:
        if isinstance(cancel, asyncio.CancelledError) and cancel.args == (c.CUT_OFF_AT_STOP,):
            return True
        cancel = cancel.__context__
    return False


def error_response(error: BaseException, request_id: str) -> JSONResponse:
    """``error`` rendered as the Gateway's error body, with its status and headers."""
    failure = failure_of(error)
    headers = {**NO_STORE_HEADERS, **failure.headers(), REQUEST_ID: request_id}
    return JSONResponse(failure.body(request_id), status_code=failure.status, headers=headers)


def _success(executed: Executed, parsed: Parsed, request_id: str) -> JSONResponse:
    response = executed.response
    exclude = None if parsed.include_raw and not getattr(response, c.FAILURES_FIELD, None) else {c.RAW_FIELD}
    body: dict[str, Any] = response.model_dump(mode="json", exclude=exclude)
    for failure in body.get(c.FAILURES_FIELD) or ():
        failure[c.ERROR_FIELD] = c.MSG_FAILURE.format(kind=failure[c.KIND_FIELD])
    if parsed.call.method == LIVE_DATA and any(
        [_withheld(body.get(c.EXTRA_FIELD)), _withheld(body.get(c.DOCUMENT_FIELD))]
    ):
        body.pop(c.RAW_FIELD, None)  # the backend's payload holds the same words
    headers = {**NO_STORE_HEADERS, REQUEST_ID: request_id, c.HEADER_COST_USD: usd(executed.charged_micros)}
    source = getattr(response, "cost_source", None)
    if source is not None:
        headers[c.HEADER_COST_SOURCE] = str(source)
    return JSONResponse(body, headers=headers)


def _withheld(value: Any) -> bool:
    """Whether ``value``, part of a live data answer's ``extra`` or ``document``, held a backend's own words; each
    is replaced."""
    found = False
    pairs = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ()
    for key, inner in list(pairs):
        if key in c.BACKEND_WORDS:
            if inner:  # an empty value says nothing; a list stays a list, so the answer keeps its schema
                value[key], found = [c.MSG_WITHHELD] if isinstance(inner, list) else c.MSG_WITHHELD, True
        elif key != c.INPUT_FIELD:  # a failed input's echo is the caller's own
            found = _withheld(inner) or found
    return found


def usd(micros: int) -> str:
    """``micros`` micro-dollars as a plain decimal string of dollars: 1500 is ``0.0015``."""
    return format(Decimal(micros).scaleb(c.USD_PER_MICRO_EXPONENT).normalize(), "f")


async def _body(request: Request) -> dict[str, Any]:
    """The request's JSON object, refused past :data:`~constants.MAX_BODY_BYTES` rather than read whole into memory."""
    try:
        return await json_object(request, c.MAX_BODY_BYTES)
    except BodyRefused as refused:
        raise ApiError(ApiCode.INVALID_REQUEST, c.MSG_BODY_TOO_LARGE if refused.too_large else c.MSG_BAD_JSON) from None


def _principal(request: Request) -> Principal:
    principal = getattr(request.state, "principal", None)
    if not isinstance(principal, Principal):
        raise AuthError(AuthCode.INVALID_KEY)
    return principal


def _retry_key(request: Request) -> str | None:
    """The one ``Idempotency-Key``; two are ambiguous, so the call is refused rather than one picked."""
    values = request.headers.getlist(c.HEADER_IDEMPOTENCY_KEY)
    if len(values) > 1:
        raise ApiError(ApiCode.INVALID_REQUEST, c.MSG_IDEMPOTENCY_TWICE)
    return values[0] if values else None
