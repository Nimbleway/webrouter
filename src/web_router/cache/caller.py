"""A response as it is stored, and a stored response made the caller's: what every hit goes through.

A stored response never carries what belonged to the call that fetched it -- its request id, raw payload or
routing decision -- and a router hands a hit back with the caller's own query, a zero cost from the ``cached``
source and its ``cache`` block.
Only WebRouter's own response types are cleared: a registered tool's own model is stored as it is.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from pydantic import BaseModel

from web_router._empty import empty_answer, empty_page, empty_search
from web_router.constants_cache import CACHE_DEFAULT_SEARCH_INDEX, CACHE_URL_ROUTE
from web_router.constants_cost import COST_CACHED
from web_router.constants_extract import EXTRACT_DOUBTFUL
from web_router.constants_params import PARAMS_SOURCE_ROUTER
from web_router.types import (
    BrowseResponse,
    ExtractedDocument,
    ExtractResponse,
    ResearchResponse,
    SearchResponse,
)
from web_router.types_answer import AnswerResponse
from web_router.types_cache_info import CacheInfo
from web_router.types_live_data import LiveDataResponse

_ModelT = TypeVar("_ModelT", bound=BaseModel)

_PER_CALLER = {"request_id": None, "raw": None, "decision": None}
"""What belongs to the call that fetched a response, and is never stored or served to another."""

_PER_CALL = {"elapsed_s": None, "cost_usd": None, "cost_source": None, "cache": None}
"""What the router measures on each call, set again on every hit."""

_OURS = (
    SearchResponse,
    ExtractedDocument,
    ExtractResponse,
    AnswerResponse,
    ResearchResponse,
    BrowseResponse,
    LiveDataResponse,
)
"""The models whose fields mean what the names above say. Another service's ``raw`` or ``cost_usd`` is its own."""


def held(response: Any, asked: str | None = None) -> Any:
    """``response`` as it is stored: without what belongs to the call that fetched it.

    A page fetched for the URL ``asked`` keeps no fragment its key drops: what follows a ``#`` is the caller's own, a
    token say. A backend may repeat the URL in the page's ``extra``, so a page asked for with one is stored without
    its ``extra``. A model that is not WebRouter's is copied whole, and anything else is returned as it is.
    """
    if not isinstance(response, BaseModel):
        return response
    if not isinstance(response, _OURS):
        return response.model_copy(deep=True)
    fields = type(response).model_fields
    blank: dict[str, Any] = {name: None for name in (*_PER_CALLER, *_PER_CALL) if name in fields}
    if "data_apis" in fields:
        blank["data_apis"] = []  # matched again, locally, on every call
    if isinstance(response, ExtractedDocument) and any(_dropped(url) for url in (asked or "", response.url)):
        blank |= {"url": without_dropped(response.url), "extra": {}}
    # Blanked before the deep copy, so a raw payload is never copied only to be dropped.
    return response.model_copy(update=blank).model_copy(deep=True)  # a store that keeps objects shares nothing


def _dropped(url: str) -> str:
    """The fragment of ``url`` that no key holds: every one but a hash route (``#/pricing``)."""
    fragment = url.partition("#")[2]
    return "" if fragment.startswith(CACHE_URL_ROUTE) else fragment


def without_dropped(url: str) -> str:
    """``url`` without a fragment its key drops."""
    return url.partition("#")[0] if _dropped(url) else url


def storable(response: Any, params: Mapping[str, Any]) -> bool:
    """Whether the response to a call with ``params`` may be stored: only one that is what its key says.

    Never an empty search, page or answer, since a live chain goes on past one to a backend that may do better. Nor
    an answer the vendor stopped early, a page with an error status, one that is near-empty, off the site asked for, a
    tracking pixel or a PDF's raw bytes, a search the general web answered in place of the index it named
    (:attr:`~web_router.SearchResponse.index`), or one an attached router ran with a depth or count of its own.
    """
    if isinstance(response, SearchResponse):
        general = CACHE_DEFAULT_SEARCH_INDEX
        altered = response.decision is not None and response.decision.params_source == PARAMS_SOURCE_ROUTER
        answered = (response.index or general) == (params.get("index") or general)
        return answered and not (altered or empty_search(response))
    if isinstance(response, AnswerResponse):
        return not empty_answer(response) and response.outcome != "partial"
    if isinstance(response, ExtractedDocument):
        failed = response.status_code is not None and response.status_code >= 400
        return not (failed or empty_page(response) or EXTRACT_DOUBTFUL & {*response.warnings})
    return True


def as_callers(payload: Any, info: CacheInfo, *, query: str | None, wanted: int | None, elapsed_s: float | None) -> Any:
    """A stored ``payload`` made the response to this call: its query, ``wanted`` results, a zero cost, ``info``."""
    if not isinstance(payload, BaseModel):
        return payload
    fields = type(payload).model_fields
    own = payload.model_copy(deep=True)  # first, so even a cut list shares nothing with the store
    update: dict[str, Any] = {**_PER_CALLER, "elapsed_s": elapsed_s, "cost_usd": 0.0, "cost_source": COST_CACHED}
    update["cache"] = info
    if query is not None:
        update["query"] = query
    if wanted is not None and "results" in fields:
        update["results"] = cast("Any", own).results[:wanted]
    if "data_apis" in fields:
        update["data_apis"] = []
    return own.model_copy(update={name: value for name, value in update.items() if name in fields})


def marked(response: _ModelT, info: CacheInfo) -> _ModelT:
    """``response`` with its ``cache`` block; a model without one is returned as it is."""
    if "cache" not in type(response).model_fields:
        return response
    return response.model_copy(update={"cache": info})
