"""Which mode of a search backend sends the request a benchmark measured it with.

A measured search ran as ``search(query, max_results=10, search_depth=<depth>, effort=<effort>)``. A backend's
mode is the candidate a router is shown, so a measured row ships under the mode whose request body matches that
call's: :func:`measured_mode` finds it. The release importer and a method-table builder both name modes with it.
"""

from __future__ import annotations

from typing import Any

from web_router.exceptions import WebRouterError
from web_router.providers._pinning import pinned_request
from web_router.types import SearchRequest

MEASURED: dict[str, Any] = {"query": "q", "max_results": 10}
"""What every measured search shared, besides its depth and effort."""

MEASURED_DEPTH = "fast"
"""The depth a row was measured at unless its ``call`` names another."""


def measured_body(provider: Any, depth: str, effort: str | None) -> Any:
    """What ``provider`` sends for the measured call at ``depth`` and ``effort``."""
    return provider._build_payload(SearchRequest(**{**MEASURED, "search_depth": depth, "effort": effort}))


def mode_body(provider: Any, mode: str | None) -> Any:
    """What ``provider`` sends at ``mode``, its default for none; ``None`` when it refuses the mode."""
    try:
        request = SearchRequest(**MEASURED)
        return provider._build_payload(pinned_request(provider, request, mode) if mode else request)
    except WebRouterError:
        return None


def measured_mode(provider: Any, effort: str | None, depth: str = MEASURED_DEPTH) -> tuple[bool, str | None]:
    """Whether a mode of ``provider`` sends what the call measured at ``effort`` and ``depth`` sent, and which.

    The mode is ``None`` for the backend's default, otherwise its canonical spelling, the one a router is shown.
    ``(False, None)`` means no mode sends the measured request, so the measurement cannot be run as measured.
    """
    want = measured_body(provider, depth, effort)
    for mode in (None, depth, *(f"{tier}+{depth}" for tier in getattr(provider, "tiers", ()))):
        if mode_body(provider, mode) == want:  # the default first: a mode that sends it is never shown beside it
            return True, mode if mode is None else str(pinned_request(provider, SearchRequest(**MEASURED), mode).mode)
    return False, None
