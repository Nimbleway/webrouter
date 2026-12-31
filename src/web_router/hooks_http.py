"""A policy hook that asks a policy service over HTTP: the wire format a gateway implements, schema 1.

Experimental. Each check is one POST of JSON to one URL, with ``Authorization: Bearer <token>`` when a token is set::

    {"schema": 1, "event": "before_call", "tool": "extract",
     "query": null, "urls": ["https://pastebin.com/raw/x"]}

    {"schema": 1, "event": "after_call", "tool": "search", "query": "...", "urls": [],
     "result_urls": ["https://a.example/1", "https://b.example/2"]}

and reads one decision back::

    {"decision": "allow"}
    {"decision": "deny", "reason": "pastebin.com is blocked"}
    {"decision": "filter", "drop_urls": ["https://b.example/2"]}      # after_call only

``filter`` removes every list entry whose ``url`` is listed, such as a result or a browse step. Text a backend
wrote -- an answer, a research report -- is not rewritten: a service that must keep a site out of it denies.

The hook fails closed: a timeout, a refused connection, a status other than 200 or a reply it cannot read refuses
the call, since a policy that cannot be asked cannot be said to allow. ``fail_open=True`` lets such a call through
instead, but never past a 401, 403 or 404. The MCP server attaches one from ``WEB_ROUTER_MCP_HOOK_URL``.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterator, Mapping
from typing import Any

from web_router._urls import host_of, urls_sent
from web_router.constants_checks import CHECK_TIMED_OUT, CHECK_TIMEOUT_S
from web_router.constants_http_hook import (
    HOOK_COUNTS,
    HOOK_FREE_FORM_FIELDS,
    HOOK_KEPT_URL,
    HOOK_QUERY_FIELDS,
    HOOK_SCHEMA,
    HOOK_STOP_STATUSES,
    HOOK_TIMEOUT_S,
    HOOK_URL_FIELDS,
    HOOK_WHY_UNREADABLE,
    LOG_HOOK_UNMATCHED,
    MSG_HOOK_REFUSED,
    MSG_HOOK_TIMEOUT,
    MSG_HOOK_TOKEN,
    MSG_HOOK_URL,
)
from web_router.exceptions import ConfigurationError
from web_router.exceptions_policy import PolicyConfigurationError, PolicyError, PolicyUnavailableError
from web_router.hooks import PolicyCall, strings_in
from web_router.routing.decider_http import Endpoint, post_json
from web_router.routing.remote_config import checked_timeout, load_httpx, request_headers, visible_ascii
from web_router.routing.remote_errors import RemoteRouterError
from web_router.routing.remote_url import checked_url
from web_router.vendors.masking import mask

_LOG = logging.getLogger(__name__)


class HttpHook:
    """Asks the policy service at ``url`` before and after every call; see the module for the wire format.

    ``timeout_s`` is the longest an ``after_call`` check waits. A ``before_call`` check waits that long too, but
    never more than 2 seconds.

    Raises:
        ConfigurationError: for a ``url`` that is not ``https``, or plain ``http`` to loopback, or that carries
            credentials, a query or a fragment; a ``token`` no header can carry; or a ``timeout_s`` that is not a
            positive, finite number. No message echoes the URL or the token.
    """

    def __init__(
        self, url: str, *, token: str | None = None, timeout_s: float = HOOK_TIMEOUT_S, fail_open: bool = False
    ) -> None:
        httpx = load_httpx()
        try:
            self.url = checked_url(url, httpx)
        except ConfigurationError:
            raise ConfigurationError(MSG_HOOK_URL) from None
        self._token = (token or "").strip()
        if self._token and not visible_ascii(self._token):
            raise ConfigurationError(MSG_HOOK_TOKEN)
        try:
            timeout_s = checked_timeout(timeout_s)
        except ConfigurationError:
            raise ConfigurationError(MSG_HOOK_TIMEOUT) from None
        self.fail_open = fail_open
        headers = request_headers(self._token or None)
        self._target = Endpoint(self.url, host_of(self.url), httpx.URL(self.url).host, timeout_s, headers, httpx)

    async def before_call(self, call: PolicyCall) -> None:
        """Ask about the call: its method or tool, its text and the URLs it opens."""
        await self._ask(_body("before_call", call), min(self._target.timeout_s, CHECK_TIMEOUT_S), ("allow",))

    async def after_call(self, call: PolicyCall, response: dict[str, Any]) -> dict[str, Any] | None:
        """``response`` without the entries whose ``url`` the service drops; ``None`` when it drops none.

        Raises:
            PolicyError: when the service denies the response, or drops a URL that is not in a list's entry, such
                as the page a browser is on.
        """
        body = {**_body("after_call", call), "result_urls": list(result_urls(response))}
        reply = await self._ask(body, self._target.timeout_s, ("allow", "filter"))
        if reply["decision"] == "allow":
            return None
        drop = reply.get("drop_urls")
        if not isinstance(drop, list) or not all(isinstance(url, str) for url in drop):
            raise PolicyUnavailableError(HOOK_WHY_UNREADABLE)
        if unmatched := set(drop) - set(body["result_urls"]):
            _LOG.warning(LOG_HOOK_UNMATCHED, len(unmatched))
        if not (listed := set(drop) - unmatched):
            return None
        kept: dict[str, Any] = without_urls(response, listed)
        if listed & set(result_urls(kept)):
            raise PolicyError(HOOK_KEPT_URL)
        return kept

    async def _ask(self, body: dict[str, Any], timeout_s: float, decisions: tuple[str, ...]) -> dict[str, Any]:
        """The service's reply when it is one of ``decisions``; a deny raises.

        Raises:
            PolicyError: when the service denies.
            PolicyUnavailableError: when it gives no decision in time, or one this check does not take.
            PolicyConfigurationError: when it refuses the token or the URL.
        """
        try:
            async with asyncio.timeout(timeout_s):  # all of the check: httpx's own timeout starts again at each read
                reply = await post_json(self._target, body, timeout_s)
        except RemoteRouterError as error:
            if error.status in HOOK_STOP_STATUSES:
                raise PolicyConfigurationError(MSG_HOOK_REFUSED.format(status=error.status)) from None
            raise PolicyUnavailableError(error.why) from None
        except TimeoutError:
            raise PolicyUnavailableError(CHECK_TIMED_OUT.format(seconds=timeout_s)) from None
        decision = reply.get("decision") if isinstance(reply, dict) else None
        if decision == "deny":
            reason = reply.get("reason")
            raise PolicyError(mask(reason, [self._token]) if isinstance(reason, str) else reason)
        if decision not in decisions:
            raise PolicyUnavailableError(HOOK_WHY_UNREADABLE)
        return reply  # type: ignore[no-any-return]


def _body(event: str, call: PolicyCall) -> dict[str, Any]:
    """The fields both events share."""
    query, urls = asked(call)
    return {"schema": HOOK_SCHEMA, "event": event, "tool": call.method, "query": query, "urls": urls}


def asked(call: PolicyCall) -> tuple[str | None, list[str]]:
    """The text ``call`` sends and the URLs it opens, read from its request or its MCP tool's arguments.

    A URL that is only mentioned, such as one in a search query, is in the text and not among the URLs.
    """
    sent = call.data.get("arguments", call.data)
    query = next((text for name in HOOK_QUERY_FIELDS if isinstance(text := sent.get(name), str)), None)
    urls = [] if HOOK_FREE_FORM_FIELDS.isdisjoint(sent) else urls_sent(strings_in(sent))
    for name in HOOK_URL_FIELDS:
        value = sent.get(name)
        listed = value if isinstance(value, list | tuple) else [value]
        urls += [url for url in listed if isinstance(url, str)]
    return None if query is None else _sendable(query), [_sendable(url) for url in urls]


def result_urls(value: Any) -> Iterator[str]:
    """Every ``url`` in a response, in order: on its results, documents, failures, citations and steps, and deeper."""
    if isinstance(value, Mapping):
        for key, item in value.items():
            if key == "url" and isinstance(item, str):
                yield _sendable(item)
            else:
                yield from result_urls(item)
    elif isinstance(value, list | tuple):
        for item in value:
            yield from result_urls(item)


def without_urls(value: Any, drop: set[str]) -> Any:
    """``value`` with every list entry whose ``url`` is in ``drop`` removed, however deep, and its count lowered."""
    if isinstance(value, list | tuple):
        urls = [item.get("url") if isinstance(item, Mapping) else None for item in value]
        dropped = [isinstance(url, str) and _sendable(url) in drop for url in urls]
        return [without_urls(item, drop) for item, gone in zip(value, dropped, strict=True) if not gone]
    if not isinstance(value, Mapping):
        return value
    kept = {key: without_urls(item, drop) for key, item in value.items()}
    for name, count in HOOK_COUNTS.items():
        if isinstance(value.get(name), list) and isinstance(value.get(count), int):
            kept[count] = value[count] - len(value[name]) + len(kept[name])
    return kept


def _sendable(text: str) -> str:
    """``text`` with half a surrogate pair replaced, which JSON cannot carry: it must not skip or break a check."""
    return text.encode(errors="replace").decode()


__all__ = ["HttpHook"]
