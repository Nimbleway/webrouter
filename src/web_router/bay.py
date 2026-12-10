"""Bay policy checks: a call's input and its results posted to Bay, and Bay's answer obeyed.

On only when ``BAY_URL`` and ``BAY_API_KEY`` are both set in the process environment. Each check is one POST on
the ``remote`` router's rules (:mod:`.routing.decider_http`). A check Bay does not decide lets the call through
with a warning; a 401, 403 or 404 stops it.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Coroutine, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, TypeVar
from uuid import uuid4

from pydantic import BaseModel

from web_router._environment import env_value
from web_router._urls import host_of
from web_router.constants_bay import (
    BAY_ALLOW,
    BAY_COUNTS,
    BAY_DENY,
    BAY_FIELD_CHARS,
    BAY_LIST_FIELDS,
    BAY_NO_ANSWER,
    BAY_NO_DECISION,
    BAY_NO_REASON,
    BAY_NOT_SENT,
    BAY_OVERLAP_CHARS,
    BAY_PIECE_CHARS,
    BAY_PRODUCT,
    BAY_REASONS,
    BAY_REST_ID,
    BAY_RESULT_TEXT,
    BAY_STOP_STATUSES,
    BAY_TIMEOUT_S,
    BAY_TOO_BIG,
    BAY_TOO_BIG_REASON,
    ENV_BAY_API_KEY,
    ENV_BAY_URL,
    LOG_BAY_FAIL_OPEN,
    LOG_BAY_REMOVED,
    MSG_BAY_BOTH,
    MSG_BAY_KEY,
    MSG_BAY_REFUSED,
    MSG_BAY_REMOVED,
    MSG_BAY_URL,
)
from web_router.constants_remote import REMOTE_WHY_NOT_JSON
from web_router.exceptions import ConfigurationError
from web_router.exceptions_bay import BayPolicyError
from web_router.routing.decider_http import Endpoint, post_json
from web_router.routing.remote_config import load_httpx, request_headers, visible_ascii
from web_router.routing.remote_errors import RemoteRouterError
from web_router.routing.remote_url import checked_url
from web_router.vendors.masking import mask

_LOG = logging.getLogger(__name__)
_HANDLED: ContextVar[bool] = ContextVar("web_router_bay_handled", default=False)
_ModelT = TypeVar("_ModelT", bound=BaseModel)
_T = TypeVar("_T")


@dataclass(frozen=True)
class Bay:
    """Where checks go, and the caller every check names."""

    target: Endpoint
    caller: dict[str, str]
    key: str = field(repr=False)


def bay_from_env(caller: dict[str, str]) -> Bay | None:
    """The checks ``BAY_URL`` and ``BAY_API_KEY`` turn on, or ``None`` when neither is set.

    Raises:
        ConfigurationError: for one without the other, a URL :func:`.checked_url` refuses, or a key no header
            can carry. No message echoes either value.
    """
    url, key = env_value(ENV_BAY_URL), env_value(ENV_BAY_API_KEY)
    if not url and not key:
        return None
    if not url or not key:
        raise ConfigurationError(MSG_BAY_BOTH)
    httpx = load_httpx()
    try:
        url = checked_url(url, httpx, field=ENV_BAY_URL)
    except ConfigurationError:
        raise ConfigurationError(MSG_BAY_URL) from None
    if not visible_ascii(key):
        raise ConfigurationError(MSG_BAY_KEY)
    headers = request_headers(key)
    return Bay(Endpoint(url, host_of(url), httpx.URL(url).host, BAY_TIMEOUT_S, headers, httpx), caller, key)


@contextmanager
def handled() -> Iterator[None]:
    """Skip the library's checks inside: the MCP server checks the whole tool call itself."""
    token = _HANDLED.set(True)
    try:
        yield
    finally:
        _HANDLED.reset(token)


async def ask_query(bay: Bay, product: str, sent: dict[str, Any]) -> str:
    """Ask Bay about a call's input: the request id its results check sends too.

    Raises:
        BayPolicyError: when Bay denies the call.
        ConfigurationError: when Bay refuses the key or the URL.
    """
    request_id = uuid4().hex
    if await _ask(bay, "query", product, request_id, {"input": sent}):
        _LOG.warning(LOG_BAY_FAIL_OPEN, BAY_NO_DECISION)  # item verdicts are not a decision on a query
    return request_id


async def acheck_query(bay: Bay | None, tool: str, request: BaseModel | dict[str, Any]) -> str | None:
    """:func:`ask_query` about ``request``, or ``None`` when Bay is off or the MCP server checks the call."""
    if bay is None or _HANDLED.get():
        return None
    sent = request if isinstance(request, dict) else request.model_dump(exclude_unset=True)
    return await ask_query(bay, BAY_PRODUCT[tool], sent)


def check_query(bay: Bay | None, tool: str, request: BaseModel | dict[str, Any]) -> str | None:
    """:func:`acheck_query` from sync code."""
    if bay is None or _HANDLED.get():
        return None
    return _run(acheck_query(bay, tool, request))


async def acheck_prompt(bay: Bay | None, tools: set[str], prompt: str) -> None:
    """:func:`ask_query` about ``prompt`` under the policy of each method in ``tools``, or nothing when Bay is off."""
    if bay is None or _HANDLED.get():
        return
    products = {BAY_PRODUCT[tool] for tool in tools}
    await asyncio.gather(*(ask_query(bay, product, {"prompt": prompt}) for product in products))


def check_prompt(bay: Bay | None, tools: set[str], prompt: str) -> None:
    """:func:`acheck_prompt` from sync code."""
    if bay is not None and not _HANDLED.get():
        _run(acheck_prompt(bay, tools, prompt))


async def acheck_results(bay: Bay | None, tool: str, request_id: str | None, response: _ModelT) -> _ModelT:
    """``response`` without the results Bay denied, and without ``raw`` when it denied any."""
    if bay is None or request_id is None:
        return response
    data = await acheck_data(bay, BAY_PRODUCT[tool], request_id, response.model_dump(exclude={"raw"}))
    return response if data is None else type(response).model_validate({**data, "raw": None})


def check_results(bay: Bay | None, tool: str, request_id: str | None, response: _ModelT) -> _ModelT:
    """:func:`acheck_results` from sync code."""
    if bay is None or request_id is None:
        return response
    return _run(acheck_results(bay, tool, request_id, response))


def _run(check: Coroutine[Any, Any, _T]) -> _T:
    """``check`` on a thread and a loop of its own, so it ends in a forked process and inside a running loop too."""
    with ThreadPoolExecutor(1) as pool:
        return pool.submit(asyncio.run, check).result()


async def acheck_data(bay: Bay, product: str, request_id: str, data: dict[str, Any]) -> dict[str, Any] | None:
    """``data`` without the items Bay denied, or ``None`` when it denied none.

    Raises:
        BayPolicyError: when Bay denies anything outside the items: an answer, a report, a citation.
    """
    lists = {key: data[key] for key in BAY_LIST_FIELDS if isinstance(data.get(key), list)}
    checked = {f"{key}.{i}": item for key, items in lists.items() for i, item in enumerate(items)}
    checked[BAY_REST_ID] = {key: value for key, value in data.items() if key not in (*lists, *BAY_NOT_SENT)}
    sent = [(item_id, entry) for item_id, item in checked.items() for entry in _entries(item_id, item)]
    answer = await _ask(bay, "results", product, request_id, {"results": [entry for _, entry in sent]}) if sent else []
    if not answer:
        return None
    verdicts = {str(verdict.get("id")): verdict for verdict in answer if isinstance(verdict, dict)}
    denied = {item_id: verdict for item_id, entry in sent if _denied(verdict := verdicts.get(entry["id"], {}))}
    if BAY_REST_ID in denied:
        raise BayPolicyError(denied[BAY_REST_ID].get("reason"))
    return _without(data, lists, denied) if denied else None


def _without(data: dict[str, Any], lists: dict[str, list[Any]], denied: dict[str, Any]) -> dict[str, Any]:
    """``data`` less its ``denied`` items, each logged; a denied page is one more of an extract's failures."""
    kept = dict(data)
    for key, items in lists.items():
        kept[key] = [item for i, item in enumerate(items) if f"{key}.{i}" not in denied]
        if isinstance(count := data.get(BAY_COUNTS.get(key, "")), int):
            kept[BAY_COUNTS[key]] = count - len(items) + len(kept[key])
    for item_id, verdict in denied.items():
        reason = verdict.get("reason") or BAY_NO_REASON
        _LOG.warning(LOG_BAY_REMOVED, item_id, reason)
        key, _, index = item_id.partition(".")
        if key == "documents" and isinstance(page := lists[key][int(index)], dict):
            failure = {"url": page.get("url", ""), "error": MSG_BAY_REMOVED.format(reason=reason)}
            kept["failures"] = [*(kept.get("failures") or []), {**failure, "kind": BayPolicyError.kind}]
    return kept


async def _ask(bay: Bay, check: str, product: str, request_id: str, sent: dict[str, Any]) -> list[Any]:
    """Bay's verdict on each result, empty when it gave none and the call goes through; a whole deny raises."""
    head = {"check": check, "requestId": request_id, "product": product, "caller": bay.caller}
    got: list[Any] = []
    try:
        # One deadline for the check, resends included; never the call's time left, so a late page is still checked.
        async with asyncio.timeout(bay.target.timeout_s):
            await _post(bay, head, sent, got)
    except TimeoutError:
        _LOG.warning(LOG_BAY_FAIL_OPEN, BAY_NO_ANSWER)  # verdicts already received still count
    return got


async def _post(bay: Bay, head: dict[str, Any], sent: dict[str, Any], got: list[Any]) -> None:
    """:func:`_ask`'s POST, its verdicts added to ``got``; sent again in halves on a 413, blocked if it cannot halve."""
    # Half a surrogate pair, NaN, or an object JSON cannot hold must not fail the call or skip its check.
    text = json.dumps({**head, **sent}, ensure_ascii=False, default=str).encode(errors="replace")
    body = json.loads(text, parse_constant=str)
    try:
        answer = await post_json(bay.target, body, bay.target.timeout_s)
    except RemoteRouterError as exc:
        if exc.status in BAY_STOP_STATUSES:
            raise ConfigurationError(MSG_BAY_REFUSED.format(status=exc.status)) from None
        if exc.status != BAY_TOO_BIG:
            _LOG.warning(LOG_BAY_FAIL_OPEN, exc.why)
            return
        results = sent.get("results", [])
        if not (middle := len(results) // 2):
            raise BayPolicyError(BAY_TOO_BIG_REASON) from None  # padding a call must not skip its check
        parts = (results[:middle], results[middle:])
        halves = [asyncio.create_task(_post(bay, head, {"results": part}, got)) for part in parts]
        try:
            await asyncio.gather(*halves)
        finally:
            for half in halves:
                half.cancel()  # a block or a refusal in one half stops the other
        return
    if not isinstance(answer, dict):
        answer = {"failOpenReason": REMOTE_WHY_NOT_JSON}
    found = answer.get("results")
    _mask_reasons([answer, *(found if isinstance(found, list) else [])], bay.key)
    if found and isinstance(found, list) and not answer.get("failOpenReason") and answer.get("decision") != BAY_DENY:
        got.extend(found)
    elif _denied(answer):
        raise BayPolicyError(answer.get("reason"))


def _mask_reasons(verdicts: list[Any], key: str) -> None:
    """Mask ``key`` in each verdict's reasons, which reach logs, errors and the model; nothing else is touched."""
    for verdict in verdicts:
        for name in BAY_REASONS:
            if isinstance(verdict, dict) and isinstance(text := verdict.get(name), str):
                verdict[name] = mask(text, [key])


def _entries(item_id: str, item: Any) -> list[dict[str, str]]:
    """``item`` as the results Bay reads: its texts, with every other field as JSON after its content.

    A long content goes as several overlapping pieces, so nothing can hide past a limit or across a cut. Each piece
    repeats the other texts, so a long one of those goes with the content.
    """
    fields = item if isinstance(item, dict) else {"content": item}
    texts = {name: text for name in BAY_RESULT_TEXT if isinstance(text := fields.get(name), str) and text}
    texts = {name: text for name, text in texts.items() if name == "content" or len(text) <= BAY_FIELD_CHARS}
    others = {key: value for key, value in fields.items() if key not in texts and isinstance(value, str | list | dict)}
    others = {key: value for key, value in others.items() if value}
    content = texts.pop("content", "")
    if others:
        content += "\n" + json.dumps(others, ensure_ascii=False, default=str)
    if not texts and not content:
        return []
    starts = range(0, max(1, len(content) - BAY_OVERLAP_CHARS), BAY_PIECE_CHARS - BAY_OVERLAP_CHARS)
    pieces = [content[at : at + BAY_PIECE_CHARS] for at in starts]
    return [{"id": f"{item_id}.{n}" if n else item_id, **texts, "content": piece} for n, piece in enumerate(pieces)]


def _denied(verdict: dict[str, Any]) -> bool:
    """Whether Bay denied; what it did not decide goes through with a warning."""
    why, decision = verdict.get("failOpenReason"), verdict.get("decision")
    if why or decision not in (BAY_ALLOW, BAY_DENY):
        _LOG.warning(LOG_BAY_FAIL_OPEN, why or BAY_NO_DECISION)
        return False
    return bool(decision == BAY_DENY)
