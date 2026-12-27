"""The URLs a caller hands ``extract`` or ``live_data`` directly, checked before anything is priced, held or sent.

Each URL must be an http(s) URL whose host every parser reads the same way; unless the policy allows private
networks, it must then pass the library's
``public_only`` check, which resolves the name, so a public name pointing at a private address is refused too.
A vendor fetches the URL from its own network, so a redirect it follows is outside this check. A refusal never
quotes the URL, which may carry a signed query.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from web_router.routing.url_policy import ambiguous_host, any_web_url, public_only
from web_router_gateway.api import constants as c
from web_router_gateway.api.registry import ApiCode, ApiError
from web_router_gateway.config.schema_policy import PolicyRule


def named_urls(params: Mapping[str, Any]) -> list[str]:
    """The URLs a call's ``params`` name: an extract's ``urls``, and every URL a live data run's ``inputs`` holds."""
    return [str(url) for url in params.get(c.URLS_FIELD) or ()] + input_urls(params.get(c.INPUTS_FIELD) or {})


def input_urls(inputs: object) -> list[str]:
    """Every string ``inputs`` holds, in lists and objects (keys too) at any depth, that names a fetchable scheme.

    The MCP ``live_data`` tool finds URLs in the same inputs with ``url_values`` (``web_router/mcp/urls.py``), by
    other rules, on purpose, and each finds some the other does not. Here a caller who holds a key names each URL
    itself, so every input or key that is itself a URL is checked, however it is spelled. A model calling the MCP
    tool can be steered by a page it read, so that tool checks each word inside free text, but not keys.

    Raises:
        ApiError: ``inputs`` nests deeper than ``MAX_INPUT_DEPTH`` or holds more than ``MAX_INPUT_VALUES`` values,
            so no URL in it goes unchecked.
    """
    found: list[str] = []
    pending: list[tuple[object, int]] = [(inputs, 0)]
    for count, (value, depth) in enumerate(pending, start=1):
        if depth > c.MAX_INPUT_DEPTH or count > c.MAX_INPUT_VALUES:
            raise ApiError(ApiCode.INVALID_REQUEST, c.MSG_INPUTS_TOO_LARGE)
        if isinstance(value, dict):
            pending += [(one, depth + 1) for pair in value.items() for one in pair]
        elif isinstance(value, list):
            pending += [(one, depth + 1) for one in value]
        elif _web(value):
            found.append(str(value))
    return found


def _web(value: object) -> bool:
    """Whether a URL parser could read ``value`` as a fetchable URL: as WHATWG parsers do, control characters
    and spaces at its ends, and tabs and line breaks anywhere, are ignored before its scheme is read."""
    if not isinstance(value, str):
        return False
    bare = value.strip(c.URL_TRIMMED).translate(c.URL_IGNORED).lower()
    return bare.startswith(c.FETCHABLE_SCHEMES) or (len(bare) > 1 and not bare[:2].strip(c.URL_SLASHES))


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
