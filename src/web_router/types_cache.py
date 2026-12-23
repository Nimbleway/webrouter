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
from web_router.constants_cache_messages import MSG_CACHE_OTHER_VERSION
from web_router.types import ExtractedDocument, SearchResponse
from web_router.types_answer import AnswerResponse
from web_router.types_cache_info import CacheInfo, CacheMatch, CacheStatus

PayloadT = TypeVar("PayloadT")


class CacheEntry(BaseModel, Generic[PayloadT]):
    """One stored response and what is known about it.

    The key it is stored under says what was asked; this says which vendor responded and when. ``vendor`` is stored
    but never part of the key, so a response one vendor gave serves a call another would have served.
    """

    model_config = ConfigDict(extra="forbid")

    version: int = Field(default=CACHE_ENTRY_VERSION, description="The envelope version that wrote this entry.")
    tool: str = Field(description="'search', 'extract', or a tool another service registered, e.g. 'serp.google'.")
    vendor: str = Field(description="The vendor that responded.")
    fetched_at: AwareDatetime = Field(description="When the response was fetched; freshness is checked against it.")
    requested: int | None = Field(
        default=None, description="How many results were asked for, so a stored list serves that many or fewer."
    )
    scope: str | None = Field(
        default=None,
        description=(
            "The scope the entry was keyed under: a team, an agent, an account or whatever the caller maps it to. "
            "None when the cache has none. Entries of two scopes never share a key."
        ),
    )
    written_by: str | None = Field(default=None, description="The product or service that stored the entry.")
    layer: str | None = Field(
        default=None, description="Which part of a layered store holds it; set only by a store that has layers."
    )
    payload: PayloadT


class SearchCacheEntry(CacheEntry[SearchResponse]):
    """A stored search."""

    tool: Literal["search"] = "search"


class ExtractCacheEntry(CacheEntry[ExtractedDocument]):
    """One stored page: an extract stores each URL apart, so a later call can mix hits and live fetches."""

    tool: Literal["extract"] = "extract"


class AnswerCacheEntry(CacheEntry[AnswerResponse]):
    """A stored answer."""

    tool: Literal["answer"] = "answer"


class CachePointer(CacheEntry[None]):
    """Where the newest response for a key lives, when a cache keeps one entry per vendor.

    It carries no response: ``target`` is the address of the entry that does, ``<key>:<vendor>``. Its ``vendor``
    and ``fetched_at`` are that entry's, so freshness is known before the second read.
    """

    tool: Literal["pointer"] = "pointer"
    target: str = Field(min_length=1, description="The address of the entry this points at.")
    payload: None = None


AnyCacheEntry = Annotated[
    SearchCacheEntry | ExtractCacheEntry | AnswerCacheEntry | CachePointer, Field(discriminator="tool")
]
"""Every entry type WebRouter OSS knows, told apart by ``tool``; any other tool reads as a base :class:`CacheEntry`."""

KNOWN_TOOLS: frozenset[str] = frozenset({"search", "extract", "answer", "pointer"})

ANY_CACHE_ENTRY: TypeAdapter[SearchCacheEntry | ExtractCacheEntry | AnswerCacheEntry | CachePointer] = TypeAdapter(
    AnyCacheEntry
)


def entry_from(data: Any) -> CacheEntry[Any]:
    """The entry whose ``model_dump(mode="json")`` is ``data``: typed when WebRouter OSS knows its tool, else a base
    :class:`CacheEntry`. How a store reads back what it wrote.

    Raises :class:`ValueError`, or :class:`TypeError` for a ``tool`` of the wrong type, when ``data`` is not an entry
    of this envelope version: a store returns ``None`` for it, so the call goes live.
    """
    version = data.get("version") if isinstance(data, dict) else None
    if type(version) is not int or version != CACHE_ENTRY_VERSION:  # True and 1.0 equal 1, and are no version
        raise ValueError(MSG_CACHE_OTHER_VERSION)
    if data.get("tool") in KNOWN_TOOLS:
        return ANY_CACHE_ENTRY.validate_python(data)
    return CacheEntry[Any].model_validate(data)


ENTRY_TYPES: dict[str, type[CacheEntry[Any]]] = {
    "search": SearchCacheEntry,
    "extract": ExtractCacheEntry,
    "answer": AnswerCacheEntry,
}
"""The typed entry each built-in tool is stored as; any other tool is stored as a base :class:`CacheEntry`."""

__all__ = [
    "ANY_CACHE_ENTRY",
    "ENTRY_TYPES",
    "AnswerCacheEntry",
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
