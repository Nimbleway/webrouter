"""The URLs a caller hands ``extract`` directly, checked before anything is priced, held or sent.

Each URL must be an http(s) URL whose host every parser reads the same way; unless the policy allows private
networks, it must then pass the library's
``public_only`` check, which resolves the name, so a public name pointing at a private address is refused too.
Then the policy's domain lists apply: a denied host is refused, and when an allow list is set, any host outside it.
A vendor fetches the URL from its own network, so a redirect it follows is outside this check. A refusal never
quotes the URL, which may carry a signed query.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterable, Sequence
from fnmatch import fnmatchcase
from urllib.parse import urlsplit

import httpx

from web_router.routing.url_policy import ambiguous_host, any_web_url
from web_router.routing.url_targets import TargetKind, target_refusal
from web_router_gateway.api import constants as c
from web_router_gateway.api.registry import ApiCode, ApiError
from web_router_gateway.config.schema_policy import PolicyRule

HOSTED: TargetKind = "hosted"


def check_urls(urls: Sequence[str], rule: PolicyRule) -> None:
    """Refuse the call when any of ``urls`` may not be fetched under ``rule``. Resolves names, so it blocks.

    A host a browser could read differently from :func:`urllib.parse.urlsplit` (userinfo, a backslash or a ``%`` in
    the authority) is refused first, on every policy, so no spelling slips past the domain lists.
    """
    if len(urls) > c.MAX_URLS:
        raise ApiError(ApiCode.INVALID_REQUEST, c.MSG_TOO_MANY_URLS)
    for url in urls:
        if any_web_url(url) is not None:
            raise ApiError(ApiCode.INVALID_REQUEST, c.MSG_URL_NOT_WEB)
        if ambiguous_host(url):
            raise ApiError(ApiCode.INVALID_REQUEST, c.MSG_URL_AMBIGUOUS)
        if not rule.allow_private_networks and target_refusal(url, HOSTED) is not None:
            raise ApiError(ApiCode.PRIVATE_ADDRESS_DENIED, c.MSG_PRIVATE_ADDRESS)
        if not domain_allowed(_names(url), rule.domains.deny, rule.domains.allow):
            raise ApiError(ApiCode.DOMAIN_DENIED, c.MSG_DOMAIN_DENIED)


def domain_allowed(names: Iterable[str], deny: Sequence[str], allow: Sequence[str]) -> bool:
    """Whether a host, in any of its spellings ``names``, passes the lists: no deny pattern matches any spelling
    and, when ``allow`` is set, an allow pattern matches one.

    A pattern is a host name, matched exactly, or a glob such as ``*.example.com``, which matches its subdomains.
    Both sides are compared lowercased, without a trailing dot.
    """
    spellings = {name.lower().rstrip(".") for name in names}
    if any(_matches(name, pattern) for name in spellings for pattern in deny):
        return False
    return not allow or any(_matches(name, pattern) for name in spellings for pattern in allow)


def _names(url: str) -> set[str]:
    """The host as written and in its ASCII (IDNA) form, so a pattern in either spelling matches it."""
    names = {urlsplit(url).hostname or ""}
    with contextlib.suppress(httpx.InvalidURL, UnicodeError):
        names.add(httpx.URL(url).raw_host.decode("ascii"))
    return names


def _matches(name: str, pattern: str) -> bool:
    return fnmatchcase(name, pattern.lower().rstrip("."))
