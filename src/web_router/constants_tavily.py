"""Tavily: its REST API's address, timeouts and headers, the search options it maps, and its country names.

Kept apart from :mod:`web_router.constants`, which every other provider's
settings share, so that file stops growing. The env var, depth table and
the other extract settings stay there.
"""

from __future__ import annotations

from typing import Any

from web_router.types_options import Recency

# docs.tavily.com/documentation/api-reference/endpoint/search, read 2026-11-09.

TAVILY_PARAM_NAMES = {
    "max_results": "max_results",
    "include_domains": "include_domains",
    "exclude_domains": "exclude_domains",
}
"""Normalized parameter -> Tavily field, the same names. ``search_depth`` maps to two fields; ``country``,
``locale`` and ``recency`` are translated, below. Tavily takes up to 300 included and 150 excluded domains and
answers a longer list itself."""

TAVILY_SEARCH_PARAMETERS = frozenset(
    {*TAVILY_PARAM_NAMES, "search_depth", "country", "locale", "recency", "safe_search"}
)
"""``effort`` is left out: Tavily's latency tiers live in the same ``search_depth`` field our depth uses."""

TAVILY_COUNTRIES: dict[str, str] = {
    "AD": "andorra", "AE": "united arab emirates", "AF": "afghanistan", "AL": "albania", "AM": "armenia",
    "AO": "angola", "AR": "argentina", "AT": "austria", "AU": "australia", "AZ": "azerbaijan",
    "BA": "bosnia and herzegovina", "BB": "barbados", "BD": "bangladesh", "BE": "belgium", "BF": "burkina faso",
    "BG": "bulgaria", "BH": "bahrain", "BI": "burundi", "BJ": "benin", "BN": "brunei", "BO": "bolivia",
    "BR": "brazil", "BS": "bahamas", "BT": "bhutan", "BW": "botswana", "BY": "belarus", "BZ": "belize",
    "CA": "canada", "CF": "central african republic", "CG": "congo", "CH": "switzerland", "CL": "chile",
    "CM": "cameroon", "CN": "china", "CO": "colombia", "CR": "costa rica", "CU": "cuba", "CV": "cape verde",
    "CY": "cyprus", "CZ": "czech republic", "DE": "germany", "DJ": "djibouti", "DK": "denmark",
    "DO": "dominican republic", "DZ": "algeria", "EC": "ecuador", "EE": "estonia", "EG": "egypt", "ER": "eritrea",
    "ES": "spain", "ET": "ethiopia", "FI": "finland", "FJ": "fiji", "FR": "france", "GA": "gabon",
    "GB": "united kingdom", "GE": "georgia", "GH": "ghana", "GM": "gambia", "GN": "guinea",
    "GQ": "equatorial guinea", "GR": "greece", "GT": "guatemala", "HN": "honduras", "HR": "croatia", "HT": "haiti",
    "HU": "hungary", "ID": "indonesia", "IE": "ireland", "IL": "israel", "IN": "india", "IQ": "iraq", "IR": "iran",
    "IS": "iceland", "IT": "italy", "JM": "jamaica", "JO": "jordan", "JP": "japan", "KE": "kenya",
    "KG": "kyrgyzstan", "KH": "cambodia", "KM": "comoros", "KP": "north korea", "KR": "south korea",
    "KW": "kuwait", "KZ": "kazakhstan", "LB": "lebanon", "LI": "liechtenstein", "LK": "sri lanka", "LR": "liberia",
    "LS": "lesotho", "LT": "lithuania", "LU": "luxembourg", "LV": "latvia", "LY": "libya", "MA": "morocco",
    "MC": "monaco", "MD": "moldova", "ME": "montenegro", "MG": "madagascar", "MK": "north macedonia", "ML": "mali",
    "MM": "myanmar", "MN": "mongolia", "MR": "mauritania", "MT": "malta", "MU": "mauritius", "MV": "maldives",
    "MW": "malawi", "MX": "mexico", "MY": "malaysia", "MZ": "mozambique", "NA": "namibia", "NE": "niger",
    "NG": "nigeria", "NI": "nicaragua", "NL": "netherlands", "NO": "norway", "NP": "nepal", "NZ": "new zealand",
    "OM": "oman", "PA": "panama", "PE": "peru", "PG": "papua new guinea", "PH": "philippines", "PK": "pakistan",
    "PL": "poland", "PT": "portugal", "PY": "paraguay", "QA": "qatar", "RO": "romania", "RS": "serbia",
    "RU": "russia", "RW": "rwanda", "SA": "saudi arabia", "SD": "sudan", "SE": "sweden", "SG": "singapore",
    "SI": "slovenia", "SK": "slovakia", "SN": "senegal", "SO": "somalia", "SS": "south sudan", "SV": "el salvador",
    "SY": "syria", "TD": "chad", "TG": "togo", "TH": "thailand", "TJ": "tajikistan", "TM": "turkmenistan",
    "TN": "tunisia", "TR": "turkey", "TT": "trinidad and tobago", "TW": "taiwan", "TZ": "tanzania",
    "UA": "ukraine", "UG": "uganda", "US": "united states", "UY": "uruguay", "UZ": "uzbekistan", "VE": "venezuela",
    "VN": "vietnam", "YE": "yemen", "ZA": "south africa", "ZM": "zambia", "ZW": "zimbabwe",
}  # fmt: skip
"""ISO code -> the lowercase English name Tavily's ``country`` takes, for all 166 it lists; it rejects the code.

A boost toward the country, not a filter, and only on ``topic`` general (Tavily's default)."""

TAVILY_GENERAL_TOPIC = "general"

TAVILY_LANGUAGE_FILTER: dict[str, Any] = {"filter_by_language": True}
"""Sent with ``language``: without it a language only boosts ranking, and ``locale`` is a filter."""

TAVILY_RECENCY_FILTER: dict[str, Any] = {"filter_by_published_date": True}
"""Sent with ``time_range``: without it a page with no date it can detect is kept."""

TAVILY_TIME_RANGE: dict[Recency, str] = {"day": "day", "week": "week", "month": "month", "year": "year"}
"""``time_range``, by publish date or last updated date: Tavily's own values, one for one."""

MSG_TAVILY_COUNTRY = (
    "Tavily boosts only the countries it lists (166, by name), and only on topic general. Ask for one of those "
    "without another topic, leave country unset, or name another provider -- see the search table at https://docs.webrouter.net/providers#search."
)

# --- The REST API, called over httpx -------------------------------------------
# docs.tavily.com/documentation/api-reference, read 2026-12-09. What the old ``tavily-python`` SDK sent is kept: the
# same bodies, the same default timeouts, and the same reading of each error status.

TAVILY_BASE_URL = "https://api.tavily.com"
TAVILY_SEARCH_PATH = "/search"
TAVILY_EXTRACT_PATH = "/extract"

TAVILY_SEARCH_TIMEOUT = 60.0
TAVILY_EXTRACT_TIMEOUT = 30.0
"""A search's and an extract's timeout, in seconds, when the provider was given none: under a per-call deadline it is
clamped to the time left. An extract also sends it in the body, where Tavily bounds its own fetching by it."""

TAVILY_SEARCH_TIMEOUT_CAP = 120.0
"""The longest a search waits for its answer, whatever timeout it was given."""

TAVILY_KEYLESS_HEADERS = {"X-Tavily-Access-Mode": "keyless"}
"""Sent instead of a credential, on Tavily's anonymous tier."""

TAVILY_ENV_HEADERS = {"TAVILY_PROJECT": "X-Project-ID", "TAVILY_ORG_ID": "X-Tavily-Orgid"}
"""Variable -> the header that carries it on every call, for usage tracked by project or organization."""

TAVILY_HEADER_FIELDS = {
    "project_id": "X-Project-ID",
    "session_id": "X-Session-Id",
    "human_id": "X-Human-Id",
    "client_name": "X-Client-Name",
}
"""``provider_options`` that Tavily reads as a header of the one call, not as a body field."""

TAVILY_SDK_ONLY_OPTIONS = frozenset(
    {"session", "client", "proxies", "client_source", "project_id", "org_id", "session_id", "human_id", "client_name"}
)
"""Constructor options the ``tavily-python`` SDK took, which an ``httpx`` client does not."""

MSG_TAVILY_SDK_OPTION = (
    "Tavily is called over httpx now, without its SDK, so {options} is not taken. Pass httpx client options instead: "
    "transport=, proxy= or headers= (Tavily reads X-Project-ID, X-Tavily-Orgid, X-Session-Id, X-Human-Id and "
    "X-Client-Name as headers)."
)

MSG_TAVILY_KEYLESS_LIMIT = "Tavily's keyless tier refused the call ({code}): {message}"

TAVILY_FORBIDDEN_STATUSES = frozenset({403, 432, 433})
"""A refused key (403), or a plan's or pay-as-you-go limit reached (432, 433): :data:`TAVILY_LIMIT_MARKER` tells
them apart."""

TAVILY_LIMIT_MARKER = "limit"
"""A word in the error Tavily answers a :data:`TAVILY_FORBIDDEN_STATUSES` status with, lowercased, by which it says a
limit was reached rather than that the key was refused."""
