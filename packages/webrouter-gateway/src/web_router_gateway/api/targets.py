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
    """The URLs a call's ``params`` name: an extract's ``urls``, and each http(s) string a live data run's
    ``inputs`` holds, alone or in a list, at its top level."""
    found = [str(url) for url in params.get(c.URLS_FIELD) or ()]
    for value in (params.get(c.INPUTS_FIELD) or {}).values():
        found += [one for one in (value if isinstance(value, list) else [value]) if _web(one)]
    return found


def _web(value: object) -> bool:
    return isinstance(value, str) and value.strip().lower().startswith(c.WEB_SCHEMES)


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
