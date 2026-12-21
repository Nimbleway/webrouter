"""The vertical indexes a search can name, and how each backend that has one is asked for it.

A backend keeps an index behind an option of its own. :data:`INDEX_CALLS` turns the one name a caller gives
(:data:`~web_router.types_options.SearchIndex`) into that option, so nothing outside this table knows that
``index="academic"`` is Nimble's ``focus`` and Exa's ``category``. Only an index chosen by an option of the
backend's search call is listed: one behind an endpoint of its own needs a provider first.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from web_router.types_options import SearchDepth, SearchIndex
from web_router.types_provider import Provider


@dataclass(frozen=True)
class IndexCall:
    """How one backend is asked for one index."""

    options: Mapping[str, Any]
    """Its own option selecting the index, sent as ``provider_options`` would send it."""
    refuses: frozenset[str] = frozenset()
    """The shared options it will not take beside the index."""
    refuses_options: frozenset[str] = frozenset()
    """Its own options, the ones a caller passes in ``provider_options``, it will not take beside the index."""
    depths: frozenset[SearchDepth] | None = None
    """The ``search_depth`` levels the index is served at; ``None`` is every level the backend serves."""


_NIMBLE_TIME = frozenset({"time_range", "start_date", "end_date"})
"""Nimble's own spellings of a time window, which ``recency`` sends as ``time_range``."""
_EXA_DATES = frozenset({"startPublishedDate", "endPublishedDate"})
"""Exa's published-date window, which ``recency`` sends as ``startPublishedDate``."""


def _nimble_lite(focus: str) -> IndexCall:
    """A Nimble focus served at its lite depth alone.

    Live on 2026-12-08, ``search_depth='standard'`` beside one answered 422: "search_depth='standard' is only
    supported with focus 'general', 'company', ...". Unset, Nimble's own default serves it. Lite ignores a time
    window, so one beside the index is refused rather than sent and dropped.
    """
    return IndexCall(
        {"focus": focus}, depths=frozenset({"lite"}), refuses=frozenset({"recency"}), refuses_options=_NIMBLE_TIME
    )


INDEX_CALLS: Mapping[SearchIndex, Mapping[str, IndexCall]] = {
    # Nimble's company index returns records, never an answer: live on 2026-12-08 `include_answer` beside it
    # answered 422, "include_answer is not supported with focus='company'". Live on 2026-12-09 a time window did too:
    # "start_date, end_date and time_range are not supported with focus='company'".
    "company": {
        Provider.NIMBLE.value: IndexCall(
            {"focus": "company"},
            refuses=frozenset({"recency"}),
            refuses_options=frozenset({"include_answer", *_NIMBLE_TIME}),
        ),
        Provider.EXA.value: IndexCall(
            {"category": "company"}, refuses=frozenset({"recency"}), refuses_options=_EXA_DATES
        ),
    },
    # exa.ai/docs/reference/search: "`company` and `people` do not support `startPublishedDate` or
    # `endPublishedDate`", "`people` also does not support `excludeDomains`", and either answers 400.
    "people": {
        Provider.EXA.value: IndexCall(
            {"category": "people"},
            refuses=frozenset({"exclude_domains", "recency"}),
            refuses_options=frozenset({"excludeDomains", *_EXA_DATES}),
        ),
        # `search_type` is also where Perplexity's `effort` goes, so the people index has no tiers.
        Provider.PERPLEXITY.value: IndexCall({"search_type": "people"}, refuses=frozenset({"effort"})),
    },
    # Tavily boosts a country on its general topic alone. Live on 2026-12-09 news and finance answered 200 with a
    # country and ignored it, so both refuse it: a call that asks for a country must not be served as if it had one.
    "news": {
        Provider.NIMBLE.value: _nimble_lite("news"),
        Provider.EXA.value: IndexCall({"category": "news"}),
        Provider.TAVILY.value: IndexCall(
            {"topic": "news"}, refuses=frozenset({"country"}), refuses_options=frozenset({"country"})
        ),
    },
    "academic": {
        Provider.NIMBLE.value: _nimble_lite("academic"),
        Provider.EXA.value: IndexCall({"category": "publication"}),
    },
    "finance": {
        Provider.TAVILY.value: IndexCall(
            {"topic": "finance"}, refuses=frozenset({"country"}), refuses_options=frozenset({"country"})
        )
    },
    "code": {Provider.NIMBLE.value: _nimble_lite("coding")},
    "places": {Provider.NIMBLE.value: _nimble_lite("location")},
    "shopping": {Provider.NIMBLE.value: _nimble_lite("shopping")},
    "social": {Provider.NIMBLE.value: _nimble_lite("social")},
}
"""Index -> backend -> how it is asked. A row lists every backend that has the index."""

INDEX_FIELD = "index"

MSG_NO_SUCH_INDEX = (
    "Backends with a {index!r} index: {providers}. Name one of them, or leave the provider unset and 'auto' uses "
    "one you hold a key for -- see https://docs.webrouter.net/search#vertical-indexes."
)
"""Follows :data:`~web_router.constants.MSG_UNSUPPORTED_VALUES` when the provider named has no such index."""

MSG_INDEX_REFUSES = (
    "Its {index!r} index does not take {names}: drop {names}, leave index unset, or name another provider -- see "
    "https://docs.webrouter.net/search#vertical-indexes."
)
"""Follows the same fact for a shared option the provider maps, but not beside this index."""

MSG_INDEX_DEPTH = "Its {index!r} index is served at search_depth {levels} only: ask for that, or leave it unset."
"""Follows it for a ``search_depth`` the index is not served at."""

MSG_INDEX_OPTION = "{provider} takes index={index!r} as its own {keys}, which provider_options sets too: drop one"
"""Why ``index`` is refused beside the vendor option that selects an index: one would overwrite the other."""

MSG_INDEX_SELECTOR = "provider_options sets {keys}, which a backend with index={index!r} selects it by: drop one"
"""Why ``auto`` refuses ``index`` beside a vendor key that selects an index on one of its backends."""

MSG_INDEX_VENDOR_OPTION = "{provider} does not take {keys} beside index={index!r}: drop one"
"""Why a ``provider_options`` key is refused beside an index whose backend answers 4xx for the pair."""

MSG_INDEX_MODE = "mode {mode!r} writes {keys}, which index={index!r} sets too: drop one"
"""Why a pinned vendor mode is refused beside an index selected by the same field."""
