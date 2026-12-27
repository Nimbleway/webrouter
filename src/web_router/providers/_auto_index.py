"""``auto``'s search walk, a vertical index first.

A search that names an ``index`` first walks only the members that have it -- ``auto``'s routing passes the rest
over, as it does for any option a member does not map. When none is eligible or every one fails, the walk runs
again without the index, exactly as a search that never named one: the caller asked for a kind of result, not for
a failure, and :attr:`~web_router.SearchResponse.index` says the general web answered. An empty answer moves on
to the index's next member, but never to the general web: when every member that answered was empty, the index has
nothing to show. A search that names no index walks once, as it always did.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from dataclasses import replace
from typing import TYPE_CHECKING

from web_router.constants_index import INDEX_CALLS, INDEX_FIELD, MSG_INDEX_SELECTOR
from web_router.exceptions import UnsupportedParameterError, WebRouterError
from web_router.exceptions_typed import InvalidParameterError
from web_router.providers._attempt_loop import Order, Walk, arun, run
from web_router.providers._chain import RECOVERABLE
from web_router.providers._index import refuse_unindexed
from web_router.providers.base import SearchProvider
from web_router.routing.attempts import current_route
from web_router.types import SearchRequest, SearchResponse
from web_router.types_errors import CHAIN_STOPPING_KINDS

if TYPE_CHECKING:
    from web_router.client import WebRouter

INDEX_UNSERVED: tuple[type[WebRouterError], ...] = (UnsupportedParameterError, InvalidParameterError, *RECOVERABLE)
"""How the index walk ends when no member served the index: none maps it, each refused the request, or each failed.

A deadline or a spent budget is not among them: the call is over, and a second walk would outlive what was asked.
"""


class IndexFirst:
    """Search's walk for :class:`~web_router.providers.auto.AutoProvider`: the index's members, then every member."""

    _walk: Callable[[SearchRequest], Walk]
    _eligible: Callable[[SearchRequest], list[tuple[int, str]]]

    def _search(self, request: SearchRequest) -> SearchResponse:
        refuse_selector(request)
        try:
            return run(self._first(request), request).response  # type: ignore[no-any-return]
        except INDEX_UNSERVED as exc:
            plain = _fallback(request, exc)
            return run(self._plain(plain, request), plain).response  # type: ignore[no-any-return]

    async def _asearch(self, request: SearchRequest) -> SearchResponse:
        refuse_selector(request)
        try:
            return (await arun(self._first(request), request)).response  # type: ignore[no-any-return]
        except INDEX_UNSERVED as exc:
            plain = _fallback(request, exc)
            return (await arun(self._plain(plain, request), plain)).response  # type: ignore[no-any-return]

    def _first(self, request: SearchRequest) -> Walk:
        """The call's one walk, or with an index the walk of its members: one its index refuses beside the call's
        options (a pinned ``nimble:fast``, Nimble's ``include_answer``) is passed over, and one is the last only when
        no backend could run in the general web's walk, which follows unless an empty answer is held. An empty answer
        moves on to the next member, as in any walk."""
        walk = self._walk(request)
        if request.index is None:
            return walk
        refusals = (*walk.refusals, UnsupportedParameterError, InvalidParameterError)
        followed: Order = []
        with suppress(UnsupportedParameterError):  # no backend serves the general web: the index may still answer
            followed = self._plain(_without_index(request), request).order
        return replace(walk, followed=followed, refusals=refusals)

    def _plain(self, request: SearchRequest, indexed: SearchRequest) -> Walk:
        """The general web's walk: the call's order, then the members the index left out, in chain order.

        A routed call's order was chosen for the request with its index, so it holds only the index's members. One the
        router saw and left out stays out: only a member the index kept from the router is added.
        """
        walk = self._walk(request)
        routed = {position for position, _, _ in walk.order}
        seen = routed | _positions(self._eligible, _as_routed(indexed))
        rest = [(position, name, None) for position, name in self._eligible(request) if position not in seen]
        return replace(walk, order=[*walk.order, *rest])


def _fallback(request: SearchRequest, exc: WebRouterError) -> SearchRequest:
    """The general web's request after the index walk failed with ``exc``; ``exc`` again when it stands: no index
    was named, or the error is one that stops ``auto``'s chain."""
    if request.index is None or getattr(exc, "kind", None) in CHAIN_STOPPING_KINDS:
        raise exc
    return _without_index(request)


def _positions(eligible: Callable[[SearchRequest], list[tuple[int, str]]], request: SearchRequest) -> set[int]:
    """The chain positions eligible for ``request``; none when no member is."""
    try:
        return {position for position, _ in eligible(request)}
    except UnsupportedParameterError:
        return set()


def _as_routed(request: SearchRequest) -> SearchRequest:
    """``request`` as the call's router saw it, before the options it set: the members it could choose from."""
    route = current_route()
    if route is None or not route.router_params:
        return request
    return request.model_copy(update=dict.fromkeys(route.router_params))


def refuse_selector(request: SearchRequest) -> None:
    """Raise for a ``provider_options`` key that selects an index on a backend having the request's: the two
    disagree, and the general web would be searched under the caller's key rather than the index asked for.

    Raises:
        InvalidParameterError: naming the keys, before anything is sent.
    """
    if request.index is None:
        return
    selectors = {key for call in INDEX_CALLS[request.index].values() for key in call.options}
    if taken := ", ".join(sorted(selectors & request.provider_options.keys())):
        raise InvalidParameterError(INDEX_FIELD, MSG_INDEX_SELECTOR.format(index=request.index, keys=taken))


def refuse_index(router: WebRouter, provider: str | SearchProvider | None, request: SearchRequest) -> SearchProvider:
    """The call's backend, built once the request's index is known to suit it.

    Raises:
        UnsupportedIndexError: the backend maps no index, before it is built when named, as a missing key says less.
        InvalidParameterError: under ``auto``, a ``provider_options`` key selects an index, before a router is asked.
    """
    from web_router.registry import get_provider_class  # the registry imports the providers

    if request.index is not None and not isinstance(provider, SearchProvider):
        refuse_unindexed(get_provider_class(provider or router.default_provider), request)
    chain = router.get_provider(provider)
    refuse_unindexed(chain, request)
    if isinstance(chain, IndexFirst):
        refuse_selector(request)
    return chain


def _without_index(request: SearchRequest) -> SearchRequest:
    """The same search, of the general web."""
    return request.model_copy(update={INDEX_FIELD: None})
