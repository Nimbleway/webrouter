"""``auto``'s search walk, a vertical index first.

A search that names an ``index`` first walks only the members that have it -- ``auto``'s routing passes the rest
over, as it does for any option a member does not map. When none is eligible or every one fails, the walk runs
again without the index, exactly as a search that never named one: the caller asked for a kind of result, not for
a failure, and :attr:`~web_router.SearchResponse.index` says the general web answered. A search that names no
index walks once, as it always did.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

from web_router.constants_index import INDEX_FIELD
from web_router.exceptions import UnsupportedParameterError, WebRouterError
from web_router.exceptions_typed import InvalidParameterError
from web_router.providers._attempt_loop import Walk, arun, run
from web_router.providers._chain import RECOVERABLE
from web_router.types import SearchRequest, SearchResponse
from web_router.types_errors import CHAIN_STOPPING_KINDS

INDEX_UNSERVED: tuple[type[WebRouterError], ...] = (UnsupportedParameterError, InvalidParameterError, *RECOVERABLE)
"""How the index walk ends when no member served the index: none maps it, each refused the request, or each failed.

A deadline or a spent budget is not among them: the call is over, and a second walk would outlive what was asked.
"""


class IndexFirst:
    """Search's walk for :class:`~web_router.providers.auto.AutoProvider`: the index's members, then every member."""

    _walk: Callable[[SearchRequest], Walk]
    _eligible: Callable[[SearchRequest], list[tuple[int, str]]]

    def _search(self, request: SearchRequest) -> SearchResponse:
        try:
            return run(self._first(request), request).response  # type: ignore[no-any-return]
        except INDEX_UNSERVED as exc:
            if _ends_the_call(request, exc):
                raise
            plain = _without_index(request)
            return run(self._plain(plain), plain).response  # type: ignore[no-any-return]

    async def _asearch(self, request: SearchRequest) -> SearchResponse:
        try:
            return (await arun(self._first(request), request)).response  # type: ignore[no-any-return]
        except INDEX_UNSERVED as exc:
            if _ends_the_call(request, exc):
                raise
            plain = _without_index(request)
            return (await arun(self._plain(plain), plain)).response  # type: ignore[no-any-return]

    def _first(self, request: SearchRequest) -> Walk:
        """The call's one walk, or with an index the walk of its members: one its index refuses beside the call's
        options (a pinned ``nimble:fast``) is passed over, and none is the last, as the general web follows."""
        walk = self._walk(request)
        if request.index is None:
            return walk
        return replace(walk, followed=True, refusals=(*walk.refusals, UnsupportedParameterError))

    def _plain(self, request: SearchRequest) -> Walk:
        """The general web's walk: the call's order, then the members it leaves out, in chain order. A routed call's
        order was chosen for the request with its index, and holds only the index's members."""
        walk = self._walk(request)
        routed = {position for position, _, _ in walk.order}
        rest = [(position, name, None) for position, name in self._eligible(request) if position not in routed]
        return replace(walk, order=[*walk.order, *rest])


def _ends_the_call(request: SearchRequest, exc: WebRouterError) -> bool:
    """Whether the failure stands: no index was named, or the error is one that stops ``auto``'s chain."""
    return request.index is None or getattr(exc, "kind", None) in CHAIN_STOPPING_KINDS


def _without_index(request: SearchRequest) -> SearchRequest:
    """The same search, of the general web."""
    return request.model_copy(update={INDEX_FIELD: None})
