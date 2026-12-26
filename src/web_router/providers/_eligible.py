"""Which members of a search or answer chain can serve every option on a request."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, NamedTuple

from web_router.constants import MSG_AUTO_SKIPPED, MSG_AUTO_UNMAPPED
from web_router.constants_search import MSG_AUTO_REFUSES
from web_router.exceptions import ProviderNotInstalledError
from web_router.providers._chain import _quoted, _valued
from web_router.types import SearchRequest
from web_router.types_answer import AnswerRequest


class _Eligibility(NamedTuple):
    members: list[tuple[int, str]]
    skipped: list[str]
    unmapped: frozenset[str]
    refused: dict[str, Any]


def eligible_members(chain: Sequence[tuple[str, Any]], request: SearchRequest | AnswerRequest) -> _Eligibility:
    """Keep chain positions and collect the reasons the other members were passed over."""
    from web_router.registry import get_provider_class
    from web_router.registry_answer import get_answer_provider_class

    wanted = request.specified_parameters()
    eligible: list[tuple[int, str]] = []
    skipped: list[str] = []
    unmapped: frozenset[str] = frozenset()
    widest: frozenset[str] = frozenset()
    refused: dict[str, Any] = {}
    for position, (name, _) in enumerate(chain):
        why = ""
        if isinstance(request, SearchRequest):
            try:
                search = get_provider_class(name)
            except ProviderNotInstalledError:
                # Trying it must still report the missing extra.
                eligible.append((position, name))
                continue
            widest |= search.supported_parameters
            lacks = wanted - search.supported_parameters
            refuses = {} if lacks else search.refused_values(request)
        else:
            answer = get_answer_provider_class(name)
            lacks = wanted - answer.supported_parameters
            refuses = answer.refused_values(request)
            if refuses and not lacks:
                why = answer.why_refused(refuses)

        if not lacks and not refuses:
            eligible.append((position, name))
            continue
        if lacks:
            reason = MSG_AUTO_UNMAPPED.format(names=_quoted(lacks))
        else:
            reason = MSG_AUTO_REFUSES.format(values=_valued(refuses))
            if why:
                reason = f"{reason}: {why}"
        skipped.append(MSG_AUTO_SKIPPED.format(name=name, reasons=reason))
        unmapped |= lacks
        refused.update(refuses)

    # For search, name the option no member maps at all: that is the one to drop.
    if isinstance(request, SearchRequest):
        unmapped = frozenset(wanted - widest) or unmapped
    return _Eligibility(eligible, skipped, unmapped, refused)
