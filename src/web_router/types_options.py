"""The levels shared options are set at: how much page text, how much work, how recent, which page format, which
index; and the text a request is about -- a query, a question, a task -- refused when it is only whitespace.

Kept apart so ``types.py`` stops growing. ``types.py`` imports these back, so
``web_router.types.SearchDepth`` and the rest still resolve; this module
imports nothing of the package's, so any other module may import it.
"""

from __future__ import annotations

from typing import Annotated, Any, Final, Literal, TypedDict

from pydantic import AfterValidator, BaseModel, ConfigDict, Field
from pydantic_core import PydanticCustomError

SearchDepth = Literal["lite", "fast", "deep"]
"""How much page text comes back per result, by size.

- ``lite``: a snippet of up to about 500 characters -- cheapest, best at high volume.
- ``fast``: a truncated page body of a few thousand characters, enough for most agent reasoning.
- ``deep``: the whole page; slowest and most expensive.

The sizes are the contract: each backend maps a level onto its own vocabulary
only where what comes back fits it. A backend whose longest body is shorter
than a page refuses ``deep`` rather than quietly returning less, and one with
no snippet-sized setting refuses ``lite``: each declares the levels it serves in
:attr:`~web_router.SearchProvider.depth_levels`. How hard the backend searches is
``effort``, a separate option.
"""

SEARCH_DEPTH_DESCRIPTION = (
    "Text per result: 'lite' a snippet (~500 characters), 'fast' a few thousand, 'deep' the whole page, slowest. "
    "Unset, the backend's own default; a backend that cannot return a level's size refuses it."
)
"""What ``search_depth`` means, in the request model and the MCP schema alike."""


ResearchEffort = Literal["low", "medium", "high", "max"]
"""How much work a research run, or a search, should do before answering.

- ``low``: a quick pass, closest in cost to a deep search.
- ``medium``: the default shape of an agentic run.
- ``high``: several rounds of gathering and cross-checking.
- ``max``: everything the backend will spend on one question.

Backends name these tiers differently -- processors, effort levels, reasoning
budgets -- and some offer fewer than four. Each one maps these onto its own
vocabulary, and a backend with coarser tiers maps more than one level onto the
same setting rather than inventing a distinction it does not have.

A search reads the same four levels against the backend's own search tiers, as
:data:`SEARCH_EFFORT_DESCRIPTION` anchors them.
"""

Recency = Literal["day", "week", "month", "year"]
"""How recent a source must be: one the backend dates within the last day, week, month or year."""

RECENCY_DESCRIPTION = (
    "Only sources the backend dates within the last day, week, month or year, by publication date where it has one."
)
"""What ``recency`` means on every method that takes it.

"Dates", not "published": some backends also count a page's last-updated date,
and some keep pages they hold no date for.
"""

ExtractFormat = Literal["markdown", "html", "text"]
"""Which representation of a page to return.

- ``markdown``: the page as markdown -- structure kept, markup dropped.
- ``html``: the page's HTML, as the backend fetched it.
- ``text``: the visible text, with no markup at all.

Backends do not all offer all three: one that cannot produce the format you asked for raises
:class:`~web_router.exceptions.UnsupportedFormatError` rather than returning a different one under the same name.
See the format table at https://docs.webrouter.net/extract#formats
"""

SearchIndex = Literal["company", "people", "news", "academic", "finance", "code", "places", "shopping", "social"]
"""A vertical index a search can ask for by one name, in place of the general web.

Some backends keep an index of one kind of thing -- companies, people, news, papers -- behind an option of their
own (Nimble's ``focus``, Exa's ``category``, Tavily's ``topic``, Perplexity's ``search_type``). A caller names the
kind once and :data:`~web_router.constants_index.INDEX_CALLS` turns it into the option of whichever backend serves
the call. No backend has every kind, and most backends have none.
"""

SEARCH_INDEX_DESCRIPTION = (
    "Search a vertical index instead of the general web: 'company', 'people', 'news', 'academic', 'finance', "
    "'code', 'places', 'shopping' or 'social'. A named provider without that index is refused, naming the "
    "providers that have it. 'auto' uses a backend of yours that has it, and searches the general web when none "
    "does or all of them fail: the response's `index` says which happened. Unset searches the general web."
)
"""What search's ``index`` means, in the request model and the MCP schema alike."""

SERVED_INDEX_DESCRIPTION = (
    "The vertical index that served the search; None when the general web did, also when an index was asked of "
    "'auto' and no backend of yours could serve it."
)
"""What a response's ``index`` means: the index that answered, never merely the one asked for."""

SEARCH_EFFORT_DESCRIPTION = (
    "How hard the backend works to find results: 'medium' is what it does when unset, 'low' its fastest tier, "
    "'max' its most thorough, and 'high' sits between them or shares 'max''s setting. A backend with fewer tiers "
    "serves several levels with one setting rather than refusing any. Higher effort costs more and takes longer, "
    "by a vendor-specific amount; leave it unset unless needed."
)
"""What search's ``effort`` means, anchored so a level means the same on every backend that maps it."""


SafeSearch = Literal["off", "moderate", "strict"]
"""How much adult content a search's results, or an answer's sources, may hold: none filtered, some, or all.

Each backend sends its own setting for a level, and one with two settings serves ``moderate`` with its stricter
one, never the weaker. ``off`` is sent as well, where the backend has an off setting.
"""

SAFE_SEARCH_DESCRIPTION = (
    "Filter adult content: 'off', 'moderate' or 'strict'. 'off' runs on any backend and is sent where it has a "
    "setting; 'moderate' and 'strict' run only on a backend that filters, and one with two settings serves "
    "'moderate' with its strict one. The response's `safe_search` says what was sent."
)
"""What ``safe_search`` means, in the request models and the MCP schemas alike."""

SERVED_ANYWHERE: Final[dict[str, object]] = {"safe_search": "off"}
"""An option's value every backend serves, so a request set to it reads as unset: no backend is passed over for
asking for no filter, and a backend with an off setting still sends it."""


class SafeSearchRecord(BaseModel):
    """What a backend was sent for ``safe_search``, in its own words, and what it said back."""

    model_config = ConfigDict(extra="forbid")

    requested: SafeSearch = Field(description="The level asked for.")
    vendor_level: str | None = Field(
        description="The backend's own name for the setting sent; None when it names none (a true/false switch) "
        "or has no setting."
    )
    sent: Any = Field(description="The value sent; None when nothing was sent.")
    confirmed: str | None = Field(
        description="The level the backend says it applied, in its words; None when it says nothing."
    )


SafeSearchOption = Annotated[SafeSearch | None, Field(description=SAFE_SEARCH_DESCRIPTION)]
"""A request's ``safe_search``."""

SafeSearchServed = Annotated[
    SafeSearchRecord | None,
    Field(description="What the backend was sent for `safe_search` and what it confirmed; None when it was unset."),
]
"""A response's ``safe_search``."""


class SearchOptions(TypedDict, total=False):
    """The shared search options, by name: what a router method forwards to its request builder.

    Typed so a misspelled option fails the type check where the options are forwarded.
    """

    max_results: int | None
    search_depth: SearchDepth | None
    include_domains: list[str] | None
    exclude_domains: list[str] | None
    country: str | None
    locale: str | None
    recency: Recency | None
    effort: ResearchEffort | None
    index: SearchIndex | None
    safe_search: SafeSearch | None


MAX_RESULTS_DESCRIPTION = (
    "How many results to return; unset, the backend's own default. For an agent: 5 to 10 for most questions,"
    " more for news or a question with several parts, and 1 only when the user asked for a single link."
)
"""What a model reads about ``max_results``, in this schema and the MCP server's."""

EXTRACT_PROFILE_DESCRIPTION = "The backend's id for a saved profile whose cookies are sent with each fetch."
"""What a model reads about an extract's ``profile``."""

BLANK_TEXT_ERROR: Final = "blank_text"
"""The pydantic error type of text that is only whitespace."""

MSG_BLANK_TEXT: Final = "Text must hold something other than whitespace"
"""Why text of only whitespace is refused; read as ``Invalid query: ...`` by the routers."""


def _not_blank(value: str) -> str:
    """``value`` as written, unless it is only whitespace: no backend can search for, answer or do nothing."""
    if not value.strip():
        raise PydanticCustomError(BLANK_TEXT_ERROR, MSG_BLANK_TEXT)
    return value


NonBlankText = Annotated[str, Field(min_length=1), AfterValidator(_not_blank)]
"""At least one character that is not whitespace, kept unchanged: a search's query, an answer's or a research
run's question, a browse task. A blank one is refused before any backend is called."""
