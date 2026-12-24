"""What a shaped result says of the cache, and what ``fetch_raw`` returns for a response the cache served."""

from __future__ import annotations

from typing import Any

from web_router.constants_mcp_context import MCP_ELAPSED_DIGITS
from web_router.types_cache_info import CacheInfo


def cache_fields(response: Any) -> dict[str, Any]:
    """``response``'s ``cache`` block, cut to what a model acts on: hit or not, how old, and why not."""
    info: CacheInfo | None = getattr(response, "cache", None)
    if info is None:
        return {}
    age = None if info.age_s is None else round(info.age_s, MCP_ELAPSED_DIGITS)
    block = {"status": info.status, "age_s": age, "reason": info.reason}
    return {"cache": {key: value for key, value in block.items() if value is not None}}


def whole_of(response: Any) -> Any:
    """What ``fetch_raw`` returns for ``response``: the vendor's payload, or the response itself where a cache served
    any of it, since a cache keeps no vendor payload and the part it served would be out of reach."""
    blocks = [getattr(part, "cache", None) for part in (response, *getattr(response, "documents", ()))]
    if not any(block is not None and block.status == "hit" for block in blocks):
        return response.raw
    return response.model_dump(exclude_none=True)  # not as JSON: a live page's payload may hold what JSON cannot
