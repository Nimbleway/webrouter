"""How a router's call meets the cache: the params it is keyed by, what is stored, and what a hit returns.

A hit is the stored response, made the caller's: the caller's own query in it, no other caller's request id,
raw payload or routing decision, a cost of zero from the ``cached`` source, and the ``cache`` block saying how
old it is. A stored response never carries those either, so nothing of one caller reaches another.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from web_router.cache.caller import as_callers, without_dropped
from web_router.cache.key_specs import normalized_url
from web_router.cache.lookup import CacheLookup
from web_router.constants import DELEGATING_PROVIDERS
from web_router.constants_cache import CACHE_REASON_GOVERNANCE
from web_router.exceptions import WebRouterError
from web_router.providers._pinning import pinned_for
from web_router.routing.attempt_hooks import hooked, screened
from web_router.routing.attempts import Attempt
from web_router.types import ExtractedDocument, ExtractRequest, NormalizedRequest
from web_router.types_cache_info import CacheInfo


def request_params(chain: Any, request: NormalizedRequest) -> dict[str, Any]:
    """The params a call is keyed by: its request in the mode a pinned backend sets, and its vendor options."""
    pinned = pinned_for(chain, request)
    params = {name: getattr(pinned, name) for name in type(pinned).model_fields}
    params["provider_options"] = params.get("provider_options") or None
    return params


def lookup_call(chain: Any, request: NormalizedRequest, max_age: float | None) -> tuple[dict[str, Any], dict[str, Any]]:
    """What :meth:`.Cache.lookup` takes for ``request``: the params it is keyed by, and its keywords."""
    requested = getattr(request, "max_results", None)
    return request_params(chain, request), dict(max_age=max_age, vendor=pinned_vendor(chain), requested=requested)


def pinned_vendor(chain: Any) -> str | None:
    """The vendor a call is pinned to, or None when Auto (or max) chooses."""
    name = getattr(chain, "name", None)
    return None if name is None or name in DELEGATING_PROVIDERS else str(name)


def permitted(looked: CacheLookup, tool: Any, chain: Any, request: NormalizedRequest) -> CacheLookup:
    """``looked``, or a miss when the backend the call names refuses its request, as a format it cannot return, or when
    an ``admit`` hook in force passes over the vendor its entry came from, or the one the call names.

    A stored response is still its vendor's, so a caller refused the vendor is refused it: the call goes live, to
    the vendors the caller may use, and a call that names a refused one fails there as it does with no cache. A hook
    that stops the call stops it here, as it would a live attempt. It is shown the request in the vendor mode a
    pinned id sets, as a live call shows it; an entry does not say which mode a router chose for it.
    """
    if looked.entry is None:
        return looked
    asked = pinned_for(chain, request)
    if _refused(chain, asked):  # the live call raises the backend's own error, as with no cache
        return replace(looked, entry=None, info=CacheInfo(status="miss"))
    if not hooked():
        return looked
    vendors = {looked.vendor or looked.entry.vendor, looked.entry.vendor}
    if all(screened(Attempt(tool=tool, provider=vendor, request=asked)) for vendor in sorted(vendors)):
        return looked
    return replace(looked, entry=None, info=CacheInfo(status="miss", reason=CACHE_REASON_GOVERNANCE))


def _refused(chain: Any, request: NormalizedRequest) -> bool:
    """Whether the one backend a call names would refuse ``request`` before sending it."""
    if pinned_vendor(chain) is None:
        return False
    try:
        chain.validate(request)
    except WebRouterError:
        return True
    return False


def permitted_pages(looked: list[CacheLookup], chain: Any, request: ExtractRequest) -> list[CacheLookup]:
    """:func:`permitted` for each page, asked about its own URL alone."""
    asked = [request.model_copy(update={"urls": [url]}) for url in request.urls]
    return [permitted(one, "extract", chain, alone) for one, alone in zip(looked, asked, strict=True)]


def as_keyed(url: str) -> str:
    """``url`` as the key spells it, or as it is when it has no key."""
    try:
        return normalized_url(url)
    except ValueError:
        return url


def served(looked: CacheLookup, request: Any, elapsed_s: float) -> Any:
    """The hit ``looked`` found, made the response to ``request``: its query, a zero cost, its ``cache`` block."""
    payload = looked.entry.payload if looked.entry is not None else None
    query = getattr(request, "query", None)
    return as_callers(
        payload, looked.info, query=query, wanted=getattr(request, "max_results", None), elapsed_s=elapsed_s
    )


def served_page(looked: CacheLookup) -> ExtractedDocument:
    """One page the cache served, with its ``cache`` block, under the URL this call asked for.

    A page a redirect took elsewhere keeps the URL it landed on, as it had when it was live. Its ``extra`` is empty,
    whoever wrote the entry: a service that writes to the store itself may have kept another caller's cookies there.
    """
    page: ExtractedDocument = looked.entry.payload  # type: ignore[union-attr]
    asked = looked.params["url"]
    url = asked if as_keyed(page.url) == as_keyed(asked) else without_dropped(page.url)
    return page.model_copy(update={"url": url, "extra": {}, "cache": looked.info, "data_apis": []}).model_copy(
        deep=True
    )
