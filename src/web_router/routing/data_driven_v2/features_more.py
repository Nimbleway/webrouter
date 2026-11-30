"""More request features (topic, answer type, constraints, sources, recency, entities), and every feature by name.

Same rules as :mod:`.features`: a regex or a count over the request text, a short categorical string.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from web_router.routing.data_driven_v2.features import FEATURES as BASE
from web_router.routing.data_driven_v2.features import IGNORE

# First match wins, so the narrower topics come first. Hand-written; judged only by whether they
# raise routed quality held out, not by labelling accuracy.
TOPICS: list[tuple[str, str]] = [
    (
        "finance",
        r"stock|share\s+price|market\s+cap|revenue|earnings|profit|ipo|dividend|valuation|"
        r"invest\w*|fund(ing|raise|ed)?|nasdaq|nyse|s&p|ticker|quarterly|fiscal|10-k|10-q|sec\s+filing|"
        r"crypto|bitcoin|ethereum|interest\s+rate|inflation|gdp|bank|loan|mortgage|\$\s?\d",
    ),
    (
        "academic",
        r"paper|study|studies|journal|research(ers)?\b|arxiv|doi|citation|peer[-\s]review|thesis|"
        r"university|professor|phd|clinical\s+trial|meta[-\s]analysis|theorem|hypothesis|"
        r"protein|gene|molecul|species|physics|chemistry|biology",
    ),
    (
        "tech",
        r"software|api|sdk|github|python|javascript|java\b|code|library|framework|version\s+\d|"
        r"release\s+notes|documentation|docs\b|ai\b|llm|model|gpu|cpu|chip|app\b|android|ios\b|"
        r"linux|cloud|aws|database|open[-\s]source",
    ),
    (
        "shopping",
        r"price|cheapest|buy|deal|discount|coupon|in\s+stock|product|review(s)?\b|rating|"
        r"amazon|ebay|walmart|best\s+\w+\s+(for|under)|under\s+\$|shipping|cart|sku|brand",
    ),
    (
        "travel_local",
        r"hotel|flight|airline|airport|restaurant|near\s+me|near\s+\w+|directions|"
        r"opening\s+hours|museum|city\s+of|visit|tour|booking|reservation|weather",
    ),
    (
        "news_events",
        r"news|announce|election|president|minister|government|war|attack|crisis|"
        r"lawsuit|court|ruling|policy|regulation|law\b|bill\b|senate|congress|parliament",
    ),
    (
        "sports_ent",
        r"game|match|season|league|team|player|score|championship|olympic|world\s+cup|nba|nfl|"
        r"premier\s+league|movie|film|album|song|singer|actor|actress|series|episode|tv\s+show|"
        r"box\s+office|award|oscar|grammy|book|novel|author",
    ),
    (
        "people_org",
        r"\bceo\b|founder|who\s+(is|was)|biography|born|net\s+worth|company|headquarter|employees|"
        r"organi[sz]ation|startup|competitors?",
    ),
]
TOPIC_RE = [(name, re.compile(rf"\b({pat})", IGNORE)) for name, pat in TOPICS]

# The shape of the answer: one number, one date, a named thing, a list, yes/no, or prose.
NUMBER_RE = re.compile(
    r"\bhow\s+(many|much|long|old|tall|far|big|large|high)\b|\bwhat\s+(is|was|were|are)\s+the\s+"
    r"(number|amount|price|cost|percentage|rate|size|population|revenue|total|value|height|length)\b|"
    r"\b(number|count|percentage|amount)\s+of\b",
    IGNORE,
)
DATE_RE = re.compile(
    r"\bwhen\b|\bwhat\s+(year|date|day|month)\b|\bwhich\s+(year|date|month)\b|\bdate\s+of\b",
    IGNORE,
)
ENTITY_RE = re.compile(
    r"^\W*(who|whom|whose|which|where)\b|\bwhat\s+(is|was)\s+the\s+name\b|\bname\s+(of|the)\b",
    IGNORE,
)
LIST_RE = re.compile(
    r"\b(list|all\s+(the\s+)?\w+s|every|each|top\s+\d+|\d+\s+(best|top|largest|biggest)|"
    r"compile|enumerate|table\s+of)\b",
    IGNORE,
)
YESNO_RE = re.compile(r"^\W*(is|are|was|were|do|does|did|can|could|has|have|had|will|should)\b", IGNORE)
ANSWER_EXPLAIN_RE = re.compile(
    r"\b(why|how\s+(do|does|did|can|could|to)|explain|analy[sz]e|compare|pros\s+and\s+cons|"
    r"impact|implications?|overview|summari[sz]e|report|discuss|evaluate)\b",
    IGNORE,
)

# Conditions the answer must meet: each narrows the set of acceptable results.
CONSTRAINT_RE = re.compile(
    r"\b(between|before|after|since|during|until|from\s+\d|in\s+(19|20)\d{2}|"
    r"more\s+than|less\s+than|at\s+least|at\s+most|over\s+\$?\d|under\s+\$?\d|above|below|"
    r"excluding|except|without|only|must|within|per\b|located\s+in|based\s+in|headquartered\s+in)\b",
    IGNORE,
)


# Round 2 (time-boxed): more cheap signals, each a regex or a count.
SOURCE_REQ_RE = re.compile(
    r"\b(according\s+to|site:|from\s+(the\s+)?(official|wikipedia|sec|government|company)|"
    r"official\s+(site|website|source|page|data)|cite|citations?|sources?|primary\s+source|"
    r"on\s+(wikipedia|reddit|linkedin|github|amazon|imdb|youtube|twitter|x\.com))\b",
    IGNORE,
)
DOMAIN_RE = re.compile(r"\b[\w-]+\.(com|org|gov|edu|io|net|co|ai)\b", IGNORE)
RECENT_RE = re.compile(
    r"\b(today|tonight|yesterday|this\s+(week|month|year|quarter)|latest|current(ly)?|right\s+now|"
    r"as\s+of|recent(ly)?|newest|upcoming|20(25|26))\b",
    IGNORE,
)
CAP_RE = re.compile(r"(?<![.?!]\s)(?<!^)\b[A-Z][\w&'-]+")
NUM_RE = re.compile(r"\b\d[\d,.]*\b")


def source_req(row: dict[str, Any]) -> str:
    """The user names where the answer must come from."""
    return "yes" if SOURCE_REQ_RE.search(row["query"]) else "no"


def domain_mention(row: dict[str, Any]) -> str:
    """A site named by its domain (no full URL): a strong hint at one page or site."""
    q = row["query"]
    return "yes" if DOMAIN_RE.search(q) and "http" not in q else "no"


def recency(row: dict[str, Any]) -> str:
    """Asks for the latest state of something: providers' index freshness differs."""
    return "yes" if RECENT_RE.search(row["query"]) else "no"


def entities(row: dict[str, Any]) -> str:
    """Named things and numbers mentioned: a proxy for how specific the request is."""
    q = row["query"]
    n = len(CAP_RE.findall(q)) + len(NUM_RE.findall(q))
    return "0" if n == 0 else "1-2" if n <= 2 else "3-5" if n <= 5 else "6+"


def topic(row: dict[str, Any]) -> str:
    q = row["query"]
    for name, pattern in TOPIC_RE:
        if pattern.search(q):
            return name
    return "other"


def answer_type(row: dict[str, Any]) -> str:
    q = row["query"]
    if ANSWER_EXPLAIN_RE.search(q):
        return "explanation"
    if LIST_RE.search(q):
        return "list"
    if NUMBER_RE.search(q):
        return "number"
    if DATE_RE.search(q):
        return "date"
    if ENTITY_RE.search(q):
        return "entity"
    if YESNO_RE.match(q):
        return "yes_no"
    return "other"


def constraints(row: dict[str, Any]) -> str:
    n = len(CONSTRAINT_RE.findall(row["query"]))
    return "0" if n == 0 else "1" if n == 1 else "2+"


FEATURES: dict[str, Callable[[dict[str, Any]], str]] = {
    **BASE,
    "topic": topic,
    "answer_type": answer_type,
    "constraints": constraints,
    "source_req": source_req,
    "domain_mention": domain_mention,
    "recency": recency,
    "entities": entities,
}

# The tool table's lookup key (order matters: the table backs off from the end).
TOOL_TABLE_FEATURES = ["verb", "url_target", "plural", "kw_research", "ui_action"]


def featurize(query: str, names: list[str]) -> dict[str, str]:
    row = {"query": query, "target_url": None}
    return {n: FEATURES[n](row) for n in names}
