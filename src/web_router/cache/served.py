"""How a router's call meets the cache: the params it is keyed by, what is stored, and what a hit returns.

A hit is the stored response, made the caller's: the caller's own query in it, no other caller's request id,
raw payload or routing decision, a cost of zero from the ``cached`` source, and the ``cache`` block saying how
old it is. A stored response never carries those either, so nothing of one caller reaches another.
"""

from __future__ import annotations

from typing import Any

from web_router.cache.cache import CacheLookup
from web_router.cache.caller import as_callers, held, marked
from web_router.constants import DELEGATING_PROVIDERS
from web_router.providers._pinning import pinned_for
from web_router.types import ExtractedDocument, NormalizedRequest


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


def storable(response: Any) -> bool:
    """Whether a live response may be stored: an answer the vendor says it stopped early is partial, never."""
    return getattr(response, "outcome", "complete") != "partial"


def page_storable(page: ExtractedDocument) -> bool:
    """Whether a fetched page may be stored: a page the site answered with an error status never is."""
    return page.status_code is None or page.status_code < 400


__all__ = ["held", "marked", "page_storable", "pinned_vendor", "request_params", "served", "served_page", "storable"]
