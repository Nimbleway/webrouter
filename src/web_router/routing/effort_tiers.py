"""The price-list mode a search's ``effort`` is billed at: the vendor tier the provider sends for it.

Read from the maps the providers build their payloads from, so the tier priced is the tier sent. A tier is
named for the value it sends (``type=lite`` on Exa is ``exa-lite``); one the price list does not name stays
unpriced there, never priced as another.
"""

from __future__ import annotations

from collections.abc import Mapping

from web_router.constants_budget import EFFORT_SENDS_NOTHING
from web_router.constants_exa import EXA_MCP_TYPE_BY_EFFORT, EXA_TYPE_BY_EFFORT
from web_router.constants_keenable import KEENABLE_MODE_BY_EFFORT
from web_router.constants_linkup import LINKUP_DEPTH_BY_EFFORT
from web_router.constants_modes import PART_SEP, VENDOR_SEP
from web_router.constants_parallel import PARALLEL_MODE_BY_EFFORT
from web_router.constants_perplexity import PERPLEXITY_SEARCH_TYPE_BY_EFFORT
from web_router.providers._pinning import split_pin
from web_router.types import NormalizedRequest, ResearchEffort, SearchRequest

TIER_BY_EFFORT: Mapping[str, Mapping[ResearchEffort, str | None] | Mapping[ResearchEffort, str]] = {
    "exa": EXA_TYPE_BY_EFFORT,
    "exa-mcp": EXA_MCP_TYPE_BY_EFFORT,
    "keenable": KEENABLE_MODE_BY_EFFORT,
    "linkup": LINKUP_DEPTH_BY_EFFORT,
    "parallel": PARALLEL_MODE_BY_EFFORT,
    "perplexity": PERPLEXITY_SEARCH_TYPE_BY_EFFORT,
}
"""What each backend sends for an ``effort``; ``None`` sends nothing, so the call is the backend's default."""


def picks_unknown_tier(provider: str, request: NormalizedRequest) -> bool:
    """Whether ``request`` is a search whose ``effort`` may pick a tier the price list cannot tell: on a backend not
    in :data:`TIER_BY_EFFORT`, or beside a pinned mode, which may name another tier."""
    if not isinstance(request, SearchRequest) or request.effort in EFFORT_SENDS_NOTHING:
        return False
    backend, pinned = split_pin(provider)
    return backend not in TIER_BY_EFFORT or bool(pinned or request.mode)


def search_mode(provider: str, effort: ResearchEffort | None, depth: str | None) -> str | None:
    """The mode a search at ``effort`` and ``depth`` is priced at on ``provider``: ``exa-lite+fast``, or ``None``."""
    sent = None if effort is None or effort in EFFORT_SENDS_NOTHING else TIER_BY_EFFORT.get(provider, {}).get(effort)
    tier = f"{provider}{VENDOR_SEP}{sent}" if sent else None
    return PART_SEP.join(part for part in (tier, depth) if part) or None
