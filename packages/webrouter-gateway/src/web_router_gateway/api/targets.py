"""The URLs a caller hands ``extract`` or ``live_data`` directly, checked before anything is priced, held or sent.

Each URL must be an http(s) URL whose host every parser reads the same way; unless the policy allows private
networks, it must then pass the library's
``public_only`` check, which resolves the name, so a public name pointing at a private address is refused too.
A vendor fetches the URL from its own network, so a redirect it follows is outside this check. A refusal never
quotes the URL, which may carry a signed query.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from typing import Any

from web_router.routing.url_inputs import InputsTooLargeError
from web_router.routing.url_inputs import input_urls as find_urls
from web_router.routing.url_policy import ambiguous_host, any_web_url, public_only
from web_router_gateway.api import constants as c
from web_router_gateway.api.registry import ApiCode, ApiError
from web_router_gateway.config.schema_policy import PolicyRule


def named_urls(params: Mapping[str, Any]) -> list[str]:
    """The URLs a call's ``params`` name: an extract's ``urls``, and every URL a live data run's ``inputs`` holds."""
    return [str(url) for url in params.get(c.URLS_FIELD) or ()] + input_urls(params.get(c.INPUTS_FIELD) or {})


def input_urls(inputs: object) -> list[str]:
    """Every URL ``inputs`` holds, by the library's rule (:func:`~web_router.routing.url_inputs.input_urls`).

    Raises:
        ApiError: ``inputs`` nests deeper than ``MAX_INPUT_DEPTH`` or holds more than ``MAX_INPUT_VALUES`` values,
            so no URL in it goes unchecked.
    """
    try:
        urls: list[str] = find_urls(inputs, max_depth=c.MAX_INPUT_DEPTH, max_values=c.MAX_INPUT_VALUES)
    except InputsTooLargeError:
        raise ApiError(ApiCode.INVALID_REQUEST, c.MSG_INPUTS_TOO_LARGE) from None
    return urls


async def check_named(params: Mapping[str, Any], rule: PolicyRule) -> None:
    """:func:`check_urls` on every URL ``params`` name (:func:`named_urls`), on a worker thread: finding them reads
    every input, and checking them resolves names, so both block. Starts none when ``params`` name no URL field."""
    if params.get(c.URLS_FIELD) or params.get(c.INPUTS_FIELD):
        await asyncio.to_thread(lambda: check_urls(named_urls(params), rule))


def check_urls(urls: Sequence[str], rule: PolicyRule) -> None:
    """Refuse the call when any of ``urls`` may not be fetched under ``rule``. Resolves names, so it blocks.

    A host a browser could read differently from :func:`urllib.parse.urlsplit` (userinfo, a backslash or a ``%`` in
    the authority) is refused first, on every policy.
    """
    if len(urls) > c.MAX_URLS:
        raise ApiError(ApiCode.INVALID_REQUEST, c.MSG_TOO_MANY_URLS)
    for url in urls:
        if any_web_url(url) is not None:
            raise ApiError(ApiCode.INVALID_REQUEST, c.MSG_URL_NOT_WEB)
        if ambiguous_host(url):
            raise ApiError(ApiCode.INVALID_REQUEST, c.MSG_URL_AMBIGUOUS)
        if not rule.allow_private_networks and public_only(url) is not None:
            raise ApiError(ApiCode.PRIVATE_ADDRESS_DENIED, c.MSG_PRIVATE_ADDRESS)
