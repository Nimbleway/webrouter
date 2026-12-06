"""A call hook that asks a policy service over HTTP: the wire format a gateway implements, schema 1.

Experimental. Each routed call posts twice to one URL, as JSON with
``Authorization: Bearer <token>`` when a token is set::

    {"schema": 1, "event": "before_call", "tool": "extract",
     "query": null, "urls": ["https://pastebin.com/raw/x"]}

    {"schema": 1, "event": "after_call", "tool": "search", "query": "...", "urls": [],
     "result_urls": ["https://a.example/1", "https://b.example/2"]}

and reads one decision back::

    {"decision": "allow"}
    {"decision": "deny", "reason": "pastebin.com is blocked"}
    {"decision": "filter", "drop_urls": ["https://b.example/2"]}      # after_call only

``filter`` removes every search result, extracted document, failure,
citation and browse step whose ``url`` is listed, and clears the response's ``raw`` payload,
which would still carry them. Text a backend wrote -- an answer, a research
report -- is not rewritten: a service that must keep a site out of it denies.

The hook fails closed: a timeout, a refused connection, a non-2xx status or a
reply it cannot read refuses the call, since a policy that cannot be asked
cannot be said to allow. ``fail_open=True`` lets such a call through instead.

Only :class:`~web_router.AsyncWebRouter` awaits it, as the MCP server does;
``WEB_ROUTER_MCP_HOOK_URL`` and ``WEB_ROUTER_MCP_HOOK_TOKEN`` attach one there.
"""

from __future__ import annotations

import asyncio
import logging
import weakref
from typing import Any, TypeVar

import httpx
from pydantic import BaseModel

from web_router._urls import host_of
from web_router.exceptions import ConfigurationError
from web_router.hooks import HookedCall, HookRefusedError
from web_router.routing.remote_config import checked_timeout, request_headers, visible_ascii
from web_router.routing.remote_url import checked_url

HOOK_SCHEMA = 1
HOOK_TIMEOUT_S = 5.0
URL_LISTS = ("results", "documents", "failures", "citations", "steps")
"""The response fields whose entries carry a ``url`` a policy may drop: a browse's steps among them."""

MSG_HOOK_TOKEN = "The hook token must be visible ASCII with no spaces."
MSG_HOOK_UNREACHABLE = "policy service {host} did not answer ({why})"
MSG_HOOK_UNREADABLE = "policy service {host} sent a reply this hook cannot read"
MSG_HOOK_DENIED = "denied by policy"

_ResponseT = TypeVar("_ResponseT", bound=BaseModel)
_LOG = logging.getLogger(__name__)


def result_urls(response: BaseModel) -> list[str]:
    """Every ``url`` on the response's results, documents, failures and citations, in order."""
    urls: list[str] = []
    for name in URL_LISTS:
        for entry in getattr(response, name, None) or ():
            url = getattr(entry, "url", None)
            if isinstance(url, str):
                urls.append(url)
    return urls


def without_urls(response: _ResponseT, drop: set[str]) -> _ResponseT:
    """``response`` with every entry whose ``url`` is in ``drop`` removed, and ``raw`` cleared if any was."""
    update: dict[str, Any] = {}
    for name in URL_LISTS:
        entries = getattr(response, name, None)
        if not entries:
            continue
        kept = [entry for entry in entries if getattr(entry, "url", None) not in drop]
        if len(kept) != len(entries):
            update[name] = kept
    if update and "raw" in type(response).model_fields:
        update["raw"] = None
    return response.model_copy(update=update) if update else response


class HttpHook:
    """Asks the policy service at ``url`` before and after every call; see the module for the wire format."""

    name = "http-hook"

    def __init__(
        self,
        url: str,
        *,
        token: str | None = None,
        timeout_s: float = HOOK_TIMEOUT_S,
        fail_open: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.url = checked_url(url, httpx)
        if token is not None and token and not visible_ascii(token):
            raise ConfigurationError(MSG_HOOK_TOKEN)
        self._headers = request_headers(token or None)
        self._timeout = checked_timeout(timeout_s)
        self._fail_open = fail_open
        self._transport = transport
        # One pool per event loop: an httpx client belongs to the loop that first used it.
        self._clients: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, httpx.AsyncClient] = (
            weakref.WeakKeyDictionary()
        )
        self.name = f"http-hook({host_of(self.url)})"

    def _client(self) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        client = self._clients.get(loop)
        if client is None:
            client = self._clients[loop] = httpx.AsyncClient(timeout=self._timeout, transport=self._transport)
        return client

    async def aclose(self) -> None:
        """Close the pool this loop's calls used; a later call opens a new one."""
        client = self._clients.pop(asyncio.get_running_loop(), None)
        if client is not None:
            await client.aclose()

    async def before_call(self, call: HookedCall) -> None:
        reply = await self._ask(self._body("before_call", call))
        if reply is not None and reply.get("decision") == "deny":
            raise HookRefusedError(_reason(reply))

    async def after_call(self, call: HookedCall, response: _ResponseT) -> _ResponseT | None:
        reply = await self._ask({**self._body("after_call", call), "result_urls": result_urls(response)})
        if reply is None:
            return None
        decision = reply.get("decision")
        if decision == "deny":
            raise HookRefusedError(_reason(reply))
        if decision == "filter":
            drop = reply.get("drop_urls")
            if not isinstance(drop, list) or not all(isinstance(url, str) for url in drop):
                self._unreadable()
                return None
            return without_urls(response, set(drop))
        return None

    def _body(self, event: str, call: HookedCall) -> dict[str, Any]:
        return {"schema": HOOK_SCHEMA, "event": event, "tool": call.tool, "query": call.query, "urls": list(call.urls)}

    async def _ask(self, body: dict[str, Any]) -> dict[str, Any] | None:
        """The service's reply; ``None`` when it could not be read and the hook fails open."""
        host = host_of(self.url)
        try:
            answer = await self._client().post(self.url, json=body, headers=self._headers)
            answer.raise_for_status()
            reply = answer.json()
        except httpx.HTTPStatusError as error:
            self._failed(MSG_HOOK_UNREACHABLE.format(host=host, why=f"HTTP {error.response.status_code}"))
            return None
        except httpx.HTTPError as error:
            self._failed(MSG_HOOK_UNREACHABLE.format(host=host, why=type(error).__name__))
            return None
        except ValueError:
            self._unreadable()
            return None
        if not isinstance(reply, dict) or reply.get("decision") not in ("allow", "deny", "filter"):
            self._unreadable()
            return None
        return reply

    def _unreadable(self) -> None:
        self._failed(MSG_HOOK_UNREADABLE.format(host=host_of(self.url)))

    def _failed(self, reason: str) -> None:
        """Refuse with ``reason``; failing open, let the call through, but say so: the policy went unasked."""
        if not self._fail_open:
            raise HookRefusedError(reason)
        _LOG.warning("%s: %s; the call goes on unchecked (fail_open)", self.name, reason)


def _reason(reply: dict[str, Any]) -> str:
    reason = reply.get("reason")
    return reason if isinstance(reason, str) and reason.strip() else MSG_HOOK_DENIED
