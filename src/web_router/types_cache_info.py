"""What a response says about the cache: :class:`CacheInfo`, the ``cache`` block a search or a page carries.

Apart from :mod:`web_router.types_cache` because :mod:`web_router.types` declares the field and may import only
modules that import nothing of ours; this is one. The entries a store holds are in :mod:`web_router.types_cache`.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

CacheStatus = Literal["hit", "miss", "bypass"]
"""``hit``: served from the cache. ``miss``: fetched live and offered to it. ``bypass``: the cache was not used."""

CacheMatch = Literal["exact"]
"""How a hit matched the call. Only exact matches are served."""


class CacheInfo(BaseModel):
    """Whether one search, or one page of an extract, came from the cache, and how old it is."""

    model_config = ConfigDict(extra="forbid")

    status: CacheStatus
    reason: str | None = Field(
        default=None, description="Why the cache was bypassed, or why a live response was not stored, e.g. 'too_large'."
    )
    match: CacheMatch | None = Field(default=None, description="How a hit matched the call; None unless a hit.")
    age_s: float | None = Field(default=None, description="Seconds since the stored response was fetched; a hit only.")
    fetched_at: AwareDatetime | None = Field(
        default=None, description="When the stored response was fetched; a hit only."
    )
    vendor: str | None = Field(default=None, description="The vendor that sent the stored response; a hit only.")
    layer: str | None = Field(
        default=None, description="Which part of a layered store served the hit; set only by a store that has layers."
    )


CacheInfoField = Annotated[
    CacheInfo | None,
    Field(
        description=(
            "Whether the cache served this response (`hit`), fetched it live (`miss`) or was not used (`bypass`), "
            "and how old a hit is. None when the router has no cache."
        )
    ),
]
