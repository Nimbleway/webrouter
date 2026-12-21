"""Vertical indexes on a search backend: the vendor option an ``index`` becomes, and what is refused beside it.

A backend with an index mixes in :class:`IndexedSearchProvider` and sends :func:`index_fields` with its payload;
:data:`~web_router.constants_index.INDEX_CALLS` says the rest. The mixin refuses what the table refuses before
anything is sent, tells ``auto`` the same through ``refused_values`` so the backend is passed over rather than
asked under weaker terms. :meth:`SearchProvider.search` names the index on the answer of the backend it asked.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from web_router.constants_index import (
    INDEX_CALLS,
    INDEX_FIELD,
    MSG_INDEX_DEPTH,
    MSG_INDEX_MODE,
    MSG_INDEX_OPTION,
    MSG_INDEX_REFUSES,
    MSG_INDEX_VENDOR_OPTION,
    IndexCall,
)
from web_router.constants_modes import MODE_FIELD
from web_router.exceptions import UnsupportedParameterError
from web_router.exceptions_typed import InvalidParameterError, UnsupportedIndexError
from web_router.providers._modes import _wires, slots
from web_router.providers.base import SearchProvider
from web_router.types import SearchRequest
from web_router.types_options import SearchIndex


def index_call(index: SearchIndex, provider: str) -> IndexCall | None:
    """How ``provider`` is asked for ``index``; ``None`` when it has no such index."""
    return INDEX_CALLS[index].get(provider)


def index_depth(provider: str, index: SearchIndex | None) -> str | None:
    """The one depth ``index`` is served at on ``provider``, which an unset depth is priced at."""
    call = index_call(index, provider) if index else None
    return next(iter(call.depths)) if call and call.depths and len(call.depths) == 1 else None


def providers_with(index: SearchIndex) -> list[str]:
    """The backends that have ``index``."""
    return list(INDEX_CALLS[index])


def index_fields(provider: str, request: SearchRequest) -> dict[str, Any]:
    """The payload fields that ask ``provider`` for the request's index; none when it sets no index."""
    call = index_call(request.index, provider) if request.index else None
    return dict(call.options) if call else {}


def index_refusals(provider: str, request: SearchRequest) -> dict[str, Any]:
    """The options ``provider`` will not serve beside the request's index, by name: the index when it has none."""
    if request.index is None:
        return {}
    call = index_call(request.index, provider)
    if call is None:
        return {INDEX_FIELD: request.index}
    refused = {name: getattr(request, name) for name in call.refuses if getattr(request, name) is not None}
    if call.depths and request.search_depth not in (None, *call.depths):
        refused["search_depth"] = request.search_depth
    return refused


def refuse_unindexed(provider: SearchProvider | type[SearchProvider], request: SearchRequest) -> None:
    """Raise for an index asked of a backend that maps none, naming the backends that have it.

    Raises:
        UnsupportedIndexError: rather than the bare "does not map index", whose advice a caller cannot act on.
    """
    if request.index is not None and INDEX_FIELD not in provider.supported_parameters:
        raise UnsupportedIndexError(provider.name, request.index, providers_with(request.index))


def _refuse(provider: SearchProvider, request: SearchRequest, index: SearchIndex) -> None:
    """Raise for whatever ``provider`` cannot serve beside ``index``, before anything is sent."""
    call = index_call(index, provider.name)
    if call is None:
        raise UnsupportedIndexError(provider.name, index, providers_with(index))
    name = provider.name
    if taken := _listed(call.options.keys() & request.provider_options.keys()):
        raise InvalidParameterError(INDEX_FIELD, MSG_INDEX_OPTION.format(provider=name, index=index, keys=taken))
    if unwanted := _listed(key for key in call.refuses_options if request.provider_options.get(key)):
        message = MSG_INDEX_VENDOR_OPTION.format(provider=name, index=index, keys=unwanted)
        raise InvalidParameterError("provider_options", message)
    if request.mode and (written := _listed(call.options.keys() & _written(provider, request.mode))):
        raise InvalidParameterError(MODE_FIELD, MSG_INDEX_MODE.format(mode=request.mode, index=index, keys=written))
    if refused := index_refusals(name, request):
        levels = ", ".join(repr(level) for level in sorted(call.depths or ()))
        details = {"search_depth": MSG_INDEX_DEPTH.format(index=index, levels=levels)}
        others = _listed(option for option in refused if option not in details)
        reasons = [details[option] for option in refused if option in details]
        reasons += [MSG_INDEX_REFUSES.format(index=index, names=others)] if others else []
        raise UnsupportedParameterError(name, refused, values=refused, detail=" ".join(reasons))


def _written(provider: SearchProvider, mode: str) -> set[str]:
    """The payload fields a pinned vendor mode writes."""
    replaced, laid = _wires(provider, slots(provider, mode))
    return {*replaced, *laid}


def _listed(names: Iterable[str]) -> str:
    return ", ".join(sorted(names))


class IndexedSearchProvider(SearchProvider):
    """A search backend with a vertical index: lists ``index`` in its ``supported_parameters`` and sends
    :meth:`_index` with its payload. Everything else about an index is the table's."""

    def validate(self, request: SearchRequest) -> None:
        """As :meth:`SearchProvider.validate`, the index first: its refusals say more than "unsupported value".

        Raises:
            UnsupportedIndexError: this backend has no such index.
            InvalidParameterError: ``provider_options`` or a pinned mode sets the option that selects the index, or
                one the backend refuses beside it.
            UnsupportedParameterError: a shared option is set that the index does not take.
        """
        if request.index is not None:
            _refuse(self, request, request.index)
        super().validate(request)

    @classmethod
    def refused_values(cls, request: SearchRequest) -> dict[str, Any]:
        return super().refused_values(request) | index_refusals(cls.name, request)

    def _index(self, request: SearchRequest) -> dict[str, Any]:
        """The payload fields that ask this backend for the request's index."""
        return index_fields(self.name, request)
