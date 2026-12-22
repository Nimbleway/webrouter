"""How a router's call meets the cache: the params it is keyed by, what is stored, and what a hit returns.

A hit is the stored response, made the caller's: the caller's own query in it, no other caller's request id,
raw payload or routing decision, a cost of zero from the ``cached`` source, and the ``cache`` block saying how
old it is. A stored response never carries those either, so nothing of one caller reaches another.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from web_router.cache.cache import CacheLookup
from web_router.cache.caller import as_callers
from web_router.constants import DELEGATING_PROVIDERS
from web_router.constants_cache import CACHE_REASON_GOVERNANCE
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


def pinned_vendor(chain: Any) -> str | None:
    """The vendor a call is pinned to, or None when Auto (or max) chooses."""
    name = getattr(chain, "name", None)
    return None if name is None or name in DELEGATING_PROVIDERS else str(name)


def permitted(looked: CacheLookup, tool: Any, chain: Any, request: NormalizedRequest) -> CacheLookup:
    """``looked``, or a miss when an ``admit`` hook in force passes over the vendor its entry came from, or the one
    the call names.

    A stored response is still its vendor's, so a caller refused the vendor is refused it: the call goes live, to
    the vendors the caller may use, and a call that names a refused one fails there as it does with no cache. A hook
    that stops the call stops it here, as it would a live attempt. It is shown the request in the vendor mode a
    pinned id sets, as a live call shows it; an entry does not say which mode a router chose for it.
    """
    if looked.entry is None or not hooked():
        return looked
    asked = pinned_for(chain, request)
    vendors = {looked.vendor or looked.entry.vendor, looked.entry.vendor}
    if all(screened(Attempt(tool=tool, provider=vendor, request=asked)) for vendor in sorted(vendors)):
        return looked
    return replace(looked, entry=None, info=CacheInfo(status="miss", reason=CACHE_REASON_GOVERNANCE))


def permitted_pages(looked: list[CacheLookup], chain: Any, request: ExtractRequest) -> list[CacheLookup]:
    """:func:`permitted` for each page, asked about its own URL alone."""
    if not hooked():
        return looked
    asked = [request.model_copy(update={"urls": [url]}) for url in request.urls]
    return [permitted(one, "extract", chain, alone) for one, alone in zip(looked, asked, strict=True)]


def served(looked: CacheLookup, request: Any, elapsed_s: float) -> Any:
    """The hit ``looked`` found, made the response to ``request``: its query, a zero cost, its ``cache`` block."""
    payload = looked.entry.payload if looked.entry is not None else None
    query = getattr(request, "query", None)
    return as_callers(
        payload, looked.info, query=query, wanted=getattr(request, "max_results", None), elapsed_s=elapsed_s
    )


def served_page(looked: CacheLookup) -> ExtractedDocument:
    """One page the cache served, with its ``cache`` block."""
    page: ExtractedDocument = looked.entry.payload  # type: ignore[union-attr]
    return page.model_copy(update={"cache": looked.info, "data_apis": []}, deep=True)
