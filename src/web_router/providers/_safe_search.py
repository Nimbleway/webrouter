"""``safe_search``: one level, sent in each backend's own words, and a record of what was sent.

:data:`SAFE_SEARCH` names, for every backend that filters adult content, the field its setting goes in and, for
each level, the backend's name for the setting and the value sent. The payload, the refusals, the response's
record and the provider contract all read that one table. A backend with no row serves ``off`` alone: ``off`` never
counts as set (:data:`~web_router.types_options.SERVED_ANYWHERE`), and a higher level passes the backend over as an
option it does not map.

The backend's echo of the setting, where it sends one, is checked: an echo weaker than what was sent means it did
not filter as asked, and the answer is refused with :func:`governance_leak` after the call was billed.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Final, TypeVar, get_args

from pydantic import BaseModel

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
from web_router.exceptions import ProviderError
from web_router.types import SearchResponse
from web_router.types_errors import ERROR_KIND_UPSTREAM
from web_router.types_options import SafeSearch, SafeSearchRecord

LEVELS: Final[tuple[SafeSearch, ...]] = get_args(SafeSearch)
"""The levels, weakest first."""

OFF: Final[SafeSearch] = "off"

MSG_SAFE_SEARCH_CLASH: Final = (
    "safe_search is set beside provider_options naming the same vendor field, or on a vendor mode that takes no "
    "safe search: set it one way."
)
MSG_SAFE_SEARCH_LEAK: Final = (
    "safe_search {requested!r} was sent as {sent!r}, and the backend says it applied {confirmed!r}, a weaker "
    "setting: the answer is withheld."
)
REFUSALS: Final[Mapping[str, str]] = {"safe_search": MSG_SAFE_SEARCH_CLASH}
"""Why a ``safe_search`` value is refused, by option."""

_ResponseT = TypeVar("_ResponseT", bound=BaseModel)


@dataclass(frozen=True)
class SafeSearchMap:
    """How one backend takes ``safe_search``.

    ``levels`` maps each level to the backend's own name for its setting (``None`` for a true/false switch, which
    names none) and the value sent. ``not_with_modes`` lists vendor modes the backend serves no safe search on;
    ``echo`` is the top-level response key the backend reports its applied setting under.
    """

    field: str
    levels: Mapping[SafeSearch, tuple[str | None, Any]]
    not_with_modes: frozenset[str] = frozenset()
    echo: str | None = None


def three_levels(field: str, *, echo: str | None = None) -> SafeSearchMap:
    """A backend whose setting takes the three levels' own names."""
    return SafeSearchMap(field, {level: (level, level) for level in LEVELS}, echo=echo)


def two_levels(field: str) -> SafeSearchMap:
    """A backend with ``off`` and ``strict`` only: ``strict`` serves ``moderate`` too, never ``off``."""
    return SafeSearchMap(field, {OFF: (OFF, OFF), "moderate": ("strict", "strict"), "strict": ("strict", "strict")})


def switch(field: str, *, on: Any = True, off: Any = False, not_with_modes: Iterable[str] = ()) -> SafeSearchMap:
    """A backend with a true/false switch: ``on`` serves both filtering levels."""
    levels: dict[SafeSearch, tuple[str | None, Any]] = {OFF: (None, off), "moderate": (None, on), "strict": (None, on)}
    return SafeSearchMap(field, levels, frozenset(not_with_modes))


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


def _map(owner: object) -> SafeSearchMap | None:
    """The row of a backend name, or of a provider that maps ``safe_search``: another method of the same vendor
    (Exa's answer, say) has none."""
    if isinstance(owner, str):
        return SAFE_SEARCH.get(owner)
    mapped = "safe_search" in getattr(owner, "supported_parameters", ())
    return SAFE_SEARCH.get(getattr(owner, "name", "")) if mapped else None


def _on_mode_without(table: SafeSearchMap, request: Any) -> bool:
    mode: str = getattr(request, "mode", None) or ""
    return not table.not_with_modes.isdisjoint(mode.split(PART_SEP))


def safe_search_fields(provider: str, request: Any) -> dict[str, Any]:
    """``provider``'s payload field for the request's level: nothing when unset, or ``off`` on a mode that takes
    none."""
    table, level = _map(provider), request.safe_search
    if table is None or level is None or _on_mode_without(table, request):
        return {}
    return {table.field: table.levels[level][1]}


def refused_safe_search(owner: object, request: Any) -> dict[str, Any]:
    """The level, when ``owner`` maps it but this request sets it a second way or on a mode that takes none."""
    table, level = _map(owner), getattr(request, "safe_search", None)
    if table is None or level is None:
        return {}
    twice = table.field in request.provider_options
    return {"safe_search": level} if twice or (level != OFF and _on_mode_without(table, request)) else {}


def served(provider: Any, request: Any, response: _ResponseT) -> _ResponseT:
    """``response`` with what was sent for ``safe_search`` when ``provider`` itself answered: a chain's keeps its
    member's. A search's also names the index served (:meth:`~web_router.SearchResponse._served`).

    Raises:
        ProviderError: the backend echoed a setting weaker than the one sent (:func:`governance_leak`).
    """
    if isinstance(response, SearchResponse):
        response = response._served(provider.name, request)  # type: ignore[assignment]
    level: SafeSearch | None = request.safe_search
    if level is None or getattr(response, "provider", None) != provider.name:
        return response
    table = _map(provider)
    word, sent = table.levels[level] if table and safe_search_fields(provider.name, request) else (None, None)
    raw = getattr(response, "raw", None)
    echo = raw.get(table.echo) if table and table.echo and isinstance(raw, dict) else None
    confirmed = None if echo is None else str(echo)
    record = SafeSearchRecord(requested=level, vendor_level=word, sent=sent, confirmed=confirmed)
    if table and echo is not None and _weaker(table, record):
        raise governance_leak(provider.name, MSG_SAFE_SEARCH_LEAK.format(**record.model_dump()))
    return response.model_copy(update={"safe_search": record})


def _weaker(table: SafeSearchMap, record: SafeSearchRecord) -> bool:
    """Whether the echo filters less than the filtering setting sent; an echo in none of the table's words never
    counts as holding a filter."""
    ranks = {word: LEVELS.index(level) for level, (word, _) in table.levels.items() if word is not None}
    sent = ranks.get(record.vendor_level or "", 0)
    return ranks.get(record.confirmed or "", 0) < sent


def governance_leak(provider: str, message: str) -> ProviderError:
    """The error for an answer that broke a governance setting the call carried; the call stays billed.

    The one place this is raised from, so a typed governance error can take its place here alone.
    """
    return ProviderError(provider, message, kind=ERROR_KIND_UPSTREAM)


def contract_entry(owner: object) -> dict[str, Any] | None:
    """The ``safe_search`` block of a provider class's contract; ``None`` when it maps no setting."""
    table = _map(owner)
    if table is None:
        return None
    return {
        "field": table.field,
        "levels": {level: {"vendor": word, "sent": sent} for level, (word, sent) in table.levels.items()},
        "not_with_modes": sorted(table.not_with_modes),
        "echoes_level": table.echo,
    }
