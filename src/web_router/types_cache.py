"""What a cache store holds: :class:`CacheEntry`, its typed forms, and :class:`CachePointer`.

This envelope is the contract every store implements, the built-in ones and any written elsewhere, so a field is
added here only with a new :data:`~web_router.constants_cache.CACHE_ENTRY_VERSION`. It imports
:mod:`web_router.types` for the payloads it carries, never the reverse; the ``cache`` block a response shows is
:class:`~web_router.types_cache_info.CacheInfo`, re-exported here.
"""

from __future__ import annotations

from typing import Annotated, Any, Generic, Literal, TypeVar

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, TypeAdapter

from web_router.constants_cache import CACHE_ENTRY_VERSION
from web_router.types import ExtractedDocument, SearchResponse
from web_router.types_cache_info import CacheInfo, CacheMatch, CacheStatus

PayloadT = TypeVar("PayloadT")


class CacheEntry(BaseModel, Generic[PayloadT]):
    """One stored answer and what is known about it.

    The key it is stored under says what was asked; this says who answered and when. ``provider`` is stored but
    never part of the key, so an answer one backend gave serves a call another would have served.
    """

    model_config = ConfigDict(extra="forbid")

    version: int = Field(default=CACHE_ENTRY_VERSION, description="The envelope version that wrote this entry.")
    method: str = Field(description="'search', 'extract', or a method another service registered, e.g. 'serp.google'.")
    provider: str = Field(description="The backend that answered.")
    fetched_at: AwareDatetime = Field(description="When the answer was fetched; freshness is checked against it.")
    requested: int | None = Field(
        default=None, description="How many results were asked for, so a stored list serves that many or fewer."
    )
    written_by: str | None = Field(default=None, description="The product or service that stored the entry.")
    layer: str | None = Field(
        default=None, description="Which part of a layered store holds it; set only by a store that has layers."
    )
    payload: PayloadT


class SearchCacheEntry(CacheEntry[SearchResponse]):
    """A stored search."""

    method: Literal["search"] = "search"


class ExtractCacheEntry(CacheEntry[ExtractedDocument]):
    """One stored page: an extract stores each URL apart, so a later call can mix hits and live fetches."""

    method: Literal["extract"] = "extract"


class CachePointer(CacheEntry[None]):
    """Where the newest answer for a key lives, when a cache keeps one entry per backend.

    It carries no answer: ``target`` is the address of the entry that does, and ``provider`` and ``fetched_at``
    are that entry's, so freshness is known before the second read.
    """

    method: Literal["pointer"] = "pointer"
    target: str = Field(min_length=1, description="The address of the entry this points at.")
    payload: None = None


AnyCacheEntry = Annotated[SearchCacheEntry | ExtractCacheEntry | CachePointer, Field(discriminator="method")]
"""Every entry type web-router knows, told apart by ``method``; any other method reads as a base :class:`CacheEntry`."""

KNOWN_METHODS: frozenset[str] = frozenset({"search", "extract", "pointer"})

ANY_CACHE_ENTRY: TypeAdapter[SearchCacheEntry | ExtractCacheEntry | CachePointer] = TypeAdapter(AnyCacheEntry)


def entry_from(data: dict[str, Any]) -> CacheEntry[Any]:
    """``data`` as its typed entry when web-router knows its method, else as a base :class:`CacheEntry`."""
    if data.get("method") in KNOWN_METHODS:
        return ANY_CACHE_ENTRY.validate_python(data)
    return CacheEntry[Any].model_validate(data)


__all__ = [
    "ANY_CACHE_ENTRY",
    "AnyCacheEntry",
    "CacheEntry",
    "CacheInfo",
    "CacheMatch",
    "CachePointer",
    "CacheStatus",
    "ExtractCacheEntry",
    "SearchCacheEntry",
    "entry_from",
]
