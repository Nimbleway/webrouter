"""``safe_search`` on a response: what a backend was sent, and whether its echo of the setting holds.

An echo weaker than what was sent means the backend did not filter as asked: the answer is withheld with
:func:`governance_leak`, and a budget charges the cost the backend stated for it.
"""

from __future__ import annotations

from typing import Any, Final, TypeVar

from pydantic import BaseModel

from web_router.constants_cost import COST_STATED
from web_router.exceptions import ProviderError
from web_router.providers._safe_search import LEVELS, SafeSearchMap, safe_search_fields, table_of
from web_router.types import SearchResponse
from web_router.types_errors import ERROR_KIND_UPSTREAM
from web_router.types_options import SafeSearch, SafeSearchRecord

MSG_SAFE_SEARCH_LEAK: Final = (
    "safe_search {requested!r} was sent as {sent!r}, and the backend says it applied {confirmed!r}, a weaker "
    "setting: the answer is withheld."
)
_ResponseT = TypeVar("_ResponseT", bound=BaseModel)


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
    table = table_of(provider)
    word, sent = table.levels[level] if table and safe_search_fields(provider.name, request) else (None, None)
    raw = getattr(response, "raw", None)
    echo = raw.get(table.echo) if table and table.echo and isinstance(raw, dict) else None
    confirmed = None if echo is None else str(echo)
    record = SafeSearchRecord(requested=level, vendor_level=word, sent=sent, confirmed=confirmed)
    if table and echo is not None and _weaker(table, record):
        raise governance_leak(provider.name, MSG_SAFE_SEARCH_LEAK.format(**record.model_dump()), response)
    return response.model_copy(update={"safe_search": record})


def _weaker(table: SafeSearchMap, record: SafeSearchRecord) -> bool:
    """Whether the echo filters less than the filtering setting sent; an echo in none of the table's words never
    counts as holding a filter."""
    ranks = {word: LEVELS.index(level) for level, (word, _) in table.levels.items() if word is not None}
    sent = ranks.get(record.vendor_level or "", 0)
    return ranks.get(record.confirmed or "", 0) < sent


def governance_leak(provider: str, message: str, withheld: BaseModel) -> ProviderError:
    """The error for ``withheld``, an answer that broke a governance setting the call carried. It keeps only the
    cost the answer states, for a budget to charge.

    The one place this is raised from, so a typed governance error can take its place here alone.
    """
    error = ProviderError(provider, message, kind=ERROR_KIND_UPSTREAM)
    stated = getattr(withheld, "cost_source", None) in COST_STATED
    error.billed = getattr(withheld, "cost_usd", None) if stated else None
    return error
