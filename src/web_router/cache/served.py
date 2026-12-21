"""How a router's call meets the cache: the params it is keyed by, what is stored, and what a hit returns.

A hit is the stored response, made the caller's: the caller's own query in it, no other caller's request id,
raw payload or routing decision, a cost of zero from the ``cached`` source, and the ``cache`` block saying how
old it is. A stored response never carries those either, so nothing of one caller reaches another.
"""

from __future__ import annotations

from typing import Any, TypeVar

from pydantic import BaseModel

from web_router.cache.cache import CacheLookup
from web_router.constants import DELEGATING_PROVIDERS
from web_router.constants_cost import COST_CACHED
from web_router.providers._pinning import pinned_for
from web_router.providers._safe_search import table_of
from web_router.providers._safe_search_served import _weaker
from web_router.types import ExtractedDocument, NormalizedRequest
from web_router.types_cache_info import CacheInfo

_ModelT = TypeVar("_ModelT", bound=BaseModel)

_PER_CALLER = {"request_id": None, "raw": None, "decision": None}
"""What belongs to the call that fetched a response, and is never stored or served to another."""

_PER_CALL = {"elapsed_s": None, "cost_usd": None, "cost_source": None, "cache": None}
"""What the router measures on each call, set again on every hit."""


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


def held(response: _ModelT) -> _ModelT:
    """``response`` as it is stored: without what belongs to the call that fetched it."""
    blank: dict[str, Any] = {name: None for name in (*_PER_CALLER, *_PER_CALL) if name in type(response).model_fields}
    if "data_apis" in type(response).model_fields:
        blank["data_apis"] = []  # matched again, locally, on every call
    return response.model_copy(update=blank, deep=True)  # a store that keeps objects shares nothing with callers


def served(looked: CacheLookup, request: Any, elapsed_s: float) -> Any:
    """The hit ``looked`` found, made the response to ``request``: its query, a zero cost, its ``cache`` block.

    None when the stored response would not pass the checks a live one does, so the call goes live instead.
    """
    payload = looked.entry.payload if looked.entry is not None else None
    if payload is None or not governance_holds(payload, request):
        return None
    update: dict[str, Any] = {**_PER_CALLER, "elapsed_s": elapsed_s, "cost_usd": 0.0, "cost_source": COST_CACHED}
    update["cache"] = looked.info
    if "query" in type(payload).model_fields:
        update["query"] = request.query
    own = payload.model_copy(deep=True)  # first, so even a cut list shares nothing with the store
    wanted = getattr(request, "max_results", None)
    if wanted is not None and "results" in type(payload).model_fields:
        update["results"] = own.results[:wanted]
    fields = type(payload).model_fields
    return own.model_copy(update={name: value for name, value in update.items() if name in fields})


def served_page(looked: CacheLookup) -> ExtractedDocument:
    """One page the cache served, with its ``cache`` block."""
    page: ExtractedDocument = looked.entry.payload  # type: ignore[union-attr]
    return page.model_copy(update={"cache": looked.info, "data_apis": []}, deep=True)


def governance_holds(payload: Any, request: Any) -> bool:
    """Whether a stored response passes the governance a live one would: today, the ``safe_search`` echo.

    A live response whose vendor echoed a weaker setting than the one sent is withheld before it is ever stored,
    so this holds for every entry a built-in store wrote; it is checked again on each hit all the same.
    """
    level = getattr(request, "safe_search", None)
    if level is None:
        return True
    record = getattr(payload, "safe_search", None)
    if record is None:
        return True
    table = table_of(str(payload.provider))
    weaker = table is not None and record.confirmed is not None and _weaker(table, record)
    return record.requested == level and not weaker


def storable(response: Any) -> bool:
    """Whether a live response may be stored: an answer the vendor says it stopped early is partial, never."""
    return getattr(response, "outcome", "complete") != "partial"


def page_storable(page: ExtractedDocument) -> bool:
    """Whether a fetched page may be stored: a page the site answered with an error status never is."""
    return page.status_code is None or page.status_code < 400


def marked(response: _ModelT, info: CacheInfo) -> _ModelT:
    return response.model_copy(update={"cache": info})
