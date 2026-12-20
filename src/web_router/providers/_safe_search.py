"""``safe_search``: one level, sent in each backend's own words, and a record of what was sent.

:data:`SAFE_SEARCH` names, for every backend that filters adult content, the field its setting goes in and, for
each level, the backend's name for the setting and the value sent. The payload, the refusals, the response's
record and the provider contract all read that one table. A backend with no row serves ``off`` alone: ``off`` never
counts as set (:data:`~web_router.types_options.SERVED_ANYWHERE`), and a higher level passes the backend over as an
option it does not map.

What was sent is recorded on the response, and a backend's echo checked, by :mod:`._safe_search_served`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from dataclasses import field as default
from typing import Any, Final, get_args

from web_router.constants import (
    PROVIDER_BRAVE,
    PROVIDER_EXA,
    PROVIDER_EXA_MCP,
    PROVIDER_FIRECRAWL,
    PROVIDER_NIMBLE,
    PROVIDER_OCTEN,
    PROVIDER_OXYLABS,
    PROVIDER_SPECSTREAM,
    PROVIDER_TAVILY,
    PROVIDER_WEBIQ,
)
from web_router.constants_litellm import PROVIDER_EXA_LITELLM, PROVIDER_TAVILY_LITELLM
from web_router.constants_mode_parts import TAVILY_TIERS
from web_router.constants_modes import PART_SEP
from web_router.modes import Tier
from web_router.types_options import SafeSearch

LEVELS: Final[tuple[SafeSearch, ...]] = get_args(SafeSearch)
"""The levels, weakest first."""

OFF: Final[SafeSearch] = "off"

MSG_SAFE_SEARCH_CLASH: Final = (
    "safe_search is set beside provider_options naming the same vendor field, or on a vendor mode that takes no "
    "safe search: set it one way."
)
REFUSALS: Final[Mapping[str, str]] = {"safe_search": MSG_SAFE_SEARCH_CLASH}
"""Why a ``safe_search`` value is refused, by option."""


@dataclass(frozen=True)
class SafeSearchMap:
    """How one backend takes ``safe_search``.

        ``levels`` maps each level to the backend's own name for its setting (``None`` for a true/false switch, which
        names none) and the value sent. ``not_with_modes`` maps each vendor mode the backend serves no safe search on to
    the fields that mode sends;
        ``echo`` is the top-level response key the backend reports its applied setting under.
    """

    field: str
    levels: Mapping[SafeSearch, tuple[str | None, Any]]
    not_with_modes: Mapping[str, Mapping[str, Any]] = default(default_factory=dict)
    echo: str | None = None


def three_levels(field: str, *, echo: str | None = None) -> SafeSearchMap:
    """A backend whose setting takes the three levels' own names."""
    return SafeSearchMap(field, {level: (level, level) for level in LEVELS}, echo=echo)


def two_levels(field: str) -> SafeSearchMap:
    """A backend with ``off`` and ``strict`` only: ``strict`` serves ``moderate`` too, never ``off``."""
    return SafeSearchMap(field, {OFF: (OFF, OFF), "moderate": ("strict", "strict"), "strict": ("strict", "strict")})


def switch(
    field: str, *, on: Any = True, off: Any = False, not_with_modes: Mapping[str, Tier] | None = None
) -> SafeSearchMap:
    """A backend with a true/false switch: ``on`` serves both filtering levels."""
    levels: dict[SafeSearch, tuple[str | None, Any]] = {OFF: (None, off), "moderate": (None, on), "strict": (None, on)}
    return SafeSearchMap(field, levels, {name: tier.wire for name, tier in (not_with_modes or {}).items()})


SAFE_SEARCH: Final[Mapping[str, SafeSearchMap]] = {
    PROVIDER_BRAVE: three_levels("safesearch"),  # search and answer alike
    PROVIDER_NIMBLE: three_levels("safe_search", echo="safe_search"),
    PROVIDER_SPECSTREAM: three_levels("safe"),
    PROVIDER_WEBIQ: two_levels("safeSearch"),
    PROVIDER_OCTEN: two_levels("safesearch"),
    PROVIDER_TAVILY: switch("safe_search", not_with_modes=TAVILY_TIERS),
    PROVIDER_TAVILY_LITELLM: switch("safe_search", not_with_modes=TAVILY_TIERS),  # the same payload
    PROVIDER_FIRECRAWL: switch("safe"),
    PROVIDER_OXYLABS: switch(
        "context", on=[{"key": "safe_search", "value": True}], off=[{"key": "safe_search", "value": False}]
    ),
    PROVIDER_EXA: switch("moderation"),
    PROVIDER_EXA_MCP: switch("moderation"),
    PROVIDER_EXA_LITELLM: switch("moderation"),
}
"""Backend -> how it takes ``safe_search``. A backend listed here lists ``safe_search`` in its
``supported_parameters`` and sends :func:`safe_search_fields` with its payload (Nimble through its names table,
whose field and words are the same)."""


def table_of(owner: object) -> SafeSearchMap | None:
    """The row of a backend name, or of a provider that maps ``safe_search``: another method of the same vendor
    (Exa's answer, say) has none."""
    if isinstance(owner, str):
        return SAFE_SEARCH.get(owner)
    mapped = "safe_search" in getattr(owner, "supported_parameters", ())
    return SAFE_SEARCH.get(getattr(owner, "name", "")) if mapped else None


def _on_mode_without(table: SafeSearchMap, request: Any) -> bool:
    """Whether the request goes out as a mode with no safe search: its mode's fields with ``provider_options``
    over them, as the payload applies them."""
    parts = set((getattr(request, "mode", None) or "").split(PART_SEP))
    chosen = {key: value for name, wire in table.not_with_modes.items() if name in parts for key, value in wire.items()}
    sent = chosen | dict(getattr(request, "provider_options", None) or {})
    return any(all(sent.get(key) == value for key, value in wire.items()) for wire in table.not_with_modes.values())


def safe_search_fields(provider: str, request: Any) -> dict[str, Any]:
    """``provider``'s payload field for the request's level: nothing when unset, or ``off`` on a mode that takes
    none."""
    table, level = table_of(provider), request.safe_search
    if table is None or level is None or _on_mode_without(table, request):
        return {}
    return {table.field: table.levels[level][1]}


def refused_safe_search(owner: object, request: Any) -> dict[str, Any]:
    """The level, when ``owner`` maps it but this request sets it a second way or on a mode that takes none."""
    table, level = table_of(owner), getattr(request, "safe_search", None)
    if table is None or level is None:
        return {}
    twice = table.field in request.provider_options
    return {"safe_search": level} if twice or (level != OFF and _on_mode_without(table, request)) else {}


def contract_entry(owner: object) -> dict[str, Any] | None:
    """The ``safe_search`` block of a provider class's contract; ``None`` when it maps no setting."""
    table = table_of(owner)
    if table is None:
        return None
    return {
        "field": table.field,
        "levels": {level: {"vendor": word, "sent": sent} for level, (word, sent) in table.levels.items()},
        "not_with_modes": sorted(table.not_with_modes),
        "echoes_level": table.echo,
    }
