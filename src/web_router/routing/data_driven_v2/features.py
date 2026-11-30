"""The base request features :mod:`.tool_choice` reads (more in :mod:`.features_more`): cheap, deterministic, text-only.

Every feature is a regex or a count over the request text, returns a short categorical string, and takes
microseconds. Kept identical to the features the tables were trained on.

A feature takes a row (a dict with at least ``query``) and returns a string.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

IGNORE = re.IGNORECASE
URL_RE = re.compile(r"https?://\S+|www\.\S+|\b[\w-]+\.(com|org|net|io|gov|edu|co|ai|de|fr|uk)\b", IGNORE)
BARE_URL_RE = re.compile(r"^\s*(https?://|www\.)\S+\s*$", IGNORE)

# A page the user is already looking at, without giving its URL.
PAGE_REF_RE = re.compile(
    r"\b(this|the|that|current)\s+(web\s?)?(page|site|website|webpage|article|listing|table|post)\b"
    r"|\bon\s+(the\s+)?page\b|\bfrom\s+(the\s+)?(page|site|website)\b|\blisted\s+on\b",
    IGNORE,
)
# A site or a part of one to operate in: "on gamestop", "in the Sports section", "homepage".
SITE_REF_RE = re.compile(
    r"\b(home\s?page|section|tab|menu|website|site|portal|app)\b"
    r"|\b(on|in|at|from|via)\s+[a-z0-9-]+\.(com|org|net|io|gov|fm|co)\b"
    r"|\b(on|in|at)\s+(amazon|ebay|target|walmart|gamestop|ikea|yelp|tripadvisor|booking|expedia|"
    r"airbnb|youtube|reddit|github|linkedin|twitter|instagram|facebook|spotify|imdb|wikipedia)\b",
    IGNORE,
)
# Doing something on a site, not reading it.
UI_ACTION_RE = re.compile(
    r"\b(click|log\s?in|sign\s?(in|up)|add\s+(it\s+|them\s+|\d+\s+\w+\s+)?to\s+(the\s+|my\s+)?(cart|bag|basket|wishlist|list)|"
    r"check\s?out|fill\s+(in|out)|submit|subscribe|register|navigate|browse\s+to|go\s+to|scroll|"
    r"filter|sort\s+by|select|choose|book\s+a|reserve|apply\s+(the\s+)?filter|open\s+(the|a|one))\b",
    IGNORE,
)
COMMERCE_RE = re.compile(
    r"\b(cheapest|price[sd]?|under\s+\$|\$\d|cart|buy|purchase|order|in\s+stock|availability|"
    r"available|ticket|flight|hotel|rental|reservation|deal|discount|coupon|shipping|store)\b",
    IGNORE,
)
FRESH_RE = re.compile(
    r"\b(latest|current(ly)?|today|tonight|now|right\s+now|this\s+(week|month|year)|recent(ly)?|"
    r"upcoming|newest|live|real[-\s]?time)\b",
    IGNORE,
)
YEAR_RE = re.compile(r"\b(19|20)\d{2}\b")
YEAR_RANGE_RE = re.compile(
    r"\b(19|20)\d{2}\s*(-|–|to|through|until|and)\s*(19|20)?\d{2}\b|\bbetween\s+(19|20)\d{2}|\bfrom\s+(19|20)\d{2}",  # noqa: RUF001
    IGNORE,
)
PLURAL_RE = re.compile(
    r"\b(all|every|each|list|top\s+\d+|top\s+(five|ten|twenty)|any|which\s+\w+s\b|entries|"
    r"compile|collect|gather|enumerate|count\s+the)\b",
    IGNORE,
)
# Collections people ask to have gathered: "all mould companies near london", "suppliers in SA".
COLLECTION_RE = re.compile(
    r"\b(companies|businesses|firms|startups|agencies|brands|stores|shops|suppliers|vendors|"
    r"manufacturers|distributors|restaurants|hotels|clinics|schools|universities|people|profiles|"
    r"leads|contacts|candidates|developers|engineers|managers|executives|founders|investors|jobs|"
    r"listings|properties|products|apps|competitors|influencers|creators|events|organi[sz]ations)\b",
    IGNORE,
)
REPORT_RE = re.compile(
    r"\b(report|analy[sz]e|analysis|essay|overview|review\s+of|literature|in[-\s]depth|"
    r"comprehensive|detailed|explain|discuss|compare|comparison|pros\s+and\s+cons|implications?|"
    r"trends?|factors|impact|advancements|strategies)\b",
    IGNORE,
)
FIELDS_RE = re.compile(
    r"\(([^()]*,[^()]*)\)|\b(with|including)\s+(its|their|the)\b|\b(name|title|price|url|date|link)s?\s*(,|and)\s+\w+",
    IGNORE,
)
TABLE_RE = re.compile(r"\b(table|spreadsheet|csv|json|columns?|rows?|chronological)\b", IGNORE)

VERB_CLASSES = [
    ("extract", r"extract|scrape|pull|parse|fetch|crawl|grab|copy"),
    (
        "act",
        r"add|book|buy|purchase|order|subscribe|sign|log|register|click|fill|submit|reserve|apply|open",
    ),
    (
        "navigate",
        r"find|locate|search|look\s+up|look\s+for|browse|navigate|go|check|view|show|visit|identify",
    ),
    (
        "compile",
        r"list|compile|collect|gather|count|track|enumerate|tabulate|give\s+me\s+(a\s+)?list",
    ),
    (
        "analyze",
        r"analy[sz]e|research|conduct|write|summari[sz]e|compare|explain|discuss|evaluate|assess|investigate|review|describe",
    ),
]
# Polite or framing openers to skip before the leading verb (`*+` needs Python 3.11+).
OPENER = (
    r"^\W*(please\s+|kindly\s+|can\s+you\s+|could\s+you\s+|"
    r"i\s*(want|need|would\s+like|'d\s+like|wish)\s+(you\s+)?(to\s+)?(help\s+me\s+)?(to\s+)?|"
    r"help\s+me\s+(to\s+)?|let'?s\s+)*+"  # possessive: a repeated opener can't backtrack exponentially
)
VERB_RE = [(name, re.compile(rf"{OPENER}({pat})\b", IGNORE)) for name, pat in VERB_CLASSES]
WH_RE = re.compile(
    r"^\W*((in|on|at|for|from|by|during|under|of|to|with)\s+(what|which|whom|whose)\b|"
    r"who|whom|whose|what|when|where|which|why|how|is|are|was|were|do|does|did|can|could|"
    r"has|have|had|will|would|should|according\s+to)\b",
    IGNORE,
)
# Explanatory questions ask for reasons, mechanisms or synthesis; factoid ones for a single value.
EXPLAIN_RE = re.compile(
    r"^\W*(why\b|how\s+(do|does|did|can|could|might|should|is|are|has|have)\b(?!\s+(many|much|long|old|far))"
    r"|what\s+(are|were)\s+the\s+(main\s+|key\s+|potential\s+)?(factors|effects|impacts?|implications|"
    r"challenges|benefits|risks|differences|roles?|mechanisms|advantages|trends|strategies|causes|reasons)\b"
    r"|what\s+(factors|role|impact|effect|mechanisms?|strategies)\b|to\s+what\s+extent\b"
    r"|in\s+what\s+ways\b)",
    IGNORE,
)
# Keyword lists, one per vertical: words a user tends to write when asking for that kind of task.
# Matched anywhere in the request. Hand-written, so judge them by leave-one-source-out, not holdout.
KEYWORDS = {
    "search": r"who\s+(is|was|won|wrote|invented|founded)|what\s+(is|was)\s+the|when\s+(did|was|is|were)|"
    r"where\s+(is|was|are)|how\s+(many|much|old|tall|long|far)|what\s+year|which\s+(year|country|city)|"
    r"name\s+of|capital\s+of|population\s+of|born|founded|release\s+date|definition|meaning\s+of",
    "extract": r"extract|scrape|pull|parse|fetch|grab|from\s+(this|the)\s+(page|url|site|website|link)|"
    r"on\s+this\s+page|page\s+contents?|raw\s+(text|html)|html|markdown|json|fields?|"
    r"all\s+(the\s+)?(links|images|prices|titles|names|emails|entries|rows)",
    "research": r"research|report|analy[sz]e|analysis|compare|comparison|comprehensive|in[-\s]depth|overview|"
    r"literature|trends?|pros\s+and\s+cons|implications?|compile|landscape|survey|"
    r"why|how\s+(do|does|did|can|could)|impact|effects?\s+of|factors|each\s+of|across",
    "browse": r"click|log\s?in|sign\s?(in|up)|add\s+.{0,20}to\s+(the\s+|my\s+)?(cart|bag|basket|wishlist)|"
    r"check\s?out|fill\s+(in|out)|submit|navigate|go\s+to|book\s+a|reserve|filter|sort\s+by|select|"
    r"open\s+the|home\s?page|section|menu|cheapest|near\s+(me|\w+)|within\s+\d+\s+miles|"
    r"availab(le|ility)|in\s+stock",
}
KEYWORD_RE = {v: re.compile(rf"\b({pat})\b", IGNORE) for v, pat in KEYWORDS.items()}


def _yes(pattern: re.Pattern[str], text: str) -> str:
    return "yes" if pattern.search(text) else "no"


def url(row: dict[str, Any]) -> str:
    """Where the page is in the text: the whole query is a URL, a URL in the text, none.

    Reads the query text only, never the row's `target_url`: production `/plan` receives only the
    text, and in the v3 benchmark only extract and browse rows had a `target_url`, so reading it
    leaked the label (vertical_dataset/text_only.py)."""
    q = row["query"]
    if BARE_URL_RE.match(q):
        return "bare"
    return "in_query" if URL_RE.search(q) else "none"


# A URL that names a site (its root, or an index/home page) rather than one page on it: browse tasks
# start from a site ("use the search bar on https://shop.com"), extract tasks name the page to read.
URL_PARTS_RE = re.compile(r"https?://[^/\s?#]+(?P<path>/[^\s?#]*)?", IGNORE)
ROOT_PATH_RE = re.compile(
    r"^/?((index|home|default)(\.\w+)?|[a-z]{2}(-[a-z]{2})?|[a-z]{2}_[a-z]{2}|index_[a-z]{2})?/?$",
    IGNORE,
)


def url_target(row: dict[str, Any]) -> str:
    """Where the request's URL points: a site's root ("site"), one page on it ("page"), or no URL
    in the text ("none")."""
    m = URL_PARTS_RE.search(row["query"])
    if not m:
        return "none"
    path = (m.group("path") or "").rstrip(".,)")
    return "site" if ROOT_PATH_RE.match(path) else "page"


def has_url(row: dict[str, Any]) -> str:
    """Any URL in the text: the simplest page signal."""
    return "no" if url(row) == "none" else "yes"


def page_ref(row: dict[str, Any]) -> str:
    return _yes(PAGE_REF_RE, row["query"])


def site_ref(row: dict[str, Any]) -> str:
    return _yes(SITE_REF_RE, row["query"])


def ui_action(row: dict[str, Any]) -> str:
    return _yes(UI_ACTION_RE, row["query"])


def commerce(row: dict[str, Any]) -> str:
    return _yes(COMMERCE_RE, row["query"])


def fresh(row: dict[str, Any]) -> str:
    return _yes(FRESH_RE, row["query"])


def time_span(row: dict[str, Any]) -> str:
    """No year, one year, or a span of years (a span usually means collecting a series)."""
    q = row["query"]
    if YEAR_RANGE_RE.search(q) or len(set(re.findall(r"\b(?:19|20)\d{2}\b", q))) >= 2:
        return "range"
    return "year" if YEAR_RE.search(q) else "none"


def plural(row: dict[str, Any]) -> str:
    """Asks for many items (all, every, list, top 10) rather than one."""
    return _yes(PLURAL_RE, row["query"])


def fanout(row: dict[str, Any]) -> str:
    """Many items wanted, and whether one page holds them: from a URL (extract) or not (research)."""
    q = row["query"]
    if not (PLURAL_RE.search(q) or COLLECTION_RE.search(q)):
        return "one"
    return "many_no_url" if url(row) == "none" else "many_url"


def output(row: dict[str, Any]) -> str:
    """What comes back: a report, a table, named fields, or a plain answer."""
    q = row["query"]
    if REPORT_RE.search(q):
        return "report"
    if TABLE_RE.search(q):
        return "table"
    if FIELDS_RE.search(q):
        return "fields"
    return "answer"


def verb(row: dict[str, Any]) -> str:
    """The request's opening move: a question, or the class of its leading verb."""
    q = row["query"]
    for name, pattern in VERB_RE:
        if pattern.match(q):
            return name
    return "question" if WH_RE.match(q) else "other"


# Where a new instruction can start inside a request: a sentence break, a comma, or a request word.
# Conversational requests open with context ("I manage marketing for... Please sign in to"), so the
# instruction is often not the first clause.
CLAUSE_RE = re.compile(
    r"[.?!;:\n]+|,\s*|\b(?:pls|plz|please|can\s+you|could\s+you|would\s+you|i\s+need\s+you\s+to|"
    r"i\s+want\s+you\s+to|i'?d\s+like\s+you\s+to|help\s+me|need\s+to|want\s+to|trying\s+to)\b",
    IGNORE,
)
CONVERSATIONAL_RE = re.compile(r"^\W*(i|i'm|i've|i'd|im|we|we're|we've|my|our|me|hey|hi|hello|so|ok|okay)\b", IGNORE)
STEPS_RE = re.compile(
    r"\b(then|after\s+that|afterwards|next|once\s+(you|it|that)|first|finally|step\s*\d|"
    r"and\s+(then\s+)?(click|open|go|select|add|enter|fill|submit|choose))\b",
    IGNORE,
)


def verb_any(row: dict[str, Any]) -> str:
    """Like `verb`, but the first clause anywhere in the request that opens with an instruction:
    reads past the context a conversational request starts with."""
    q = row["query"]
    first = verb(row)
    if first != "other":
        return first
    for clause in CLAUSE_RE.split(q):
        clause = (clause or "").strip()
        if len(clause.split()) < 2:
            continue
        for name, pattern in VERB_RE:
            if pattern.match(clause):
                return name
    return "question" if any(WH_RE.match((c or "").strip()) for c in CLAUSE_RE.split(q)) else "other"


def conversational(row: dict[str, Any]) -> str:
    """Opens with the user talking about themselves, not with the instruction."""
    return _yes(CONVERSATIONAL_RE, row["query"])


def task_steps(row: dict[str, Any]) -> str:
    """A sequence of actions (then, next, and click...): a task to carry out, not a question."""
    return _yes(STEPS_RE, row["query"])


def question_type(row: dict[str, Any]) -> str:
    """For questions: a single fact (who, when, how many) or an explanation (why, how do, what factors)."""
    q = row["query"]
    if EXPLAIN_RE.match(q):
        return "explanatory"
    return "factoid" if WH_RE.match(q) or q.rstrip().endswith("?") else "none"


def _kw(vertical: str) -> Callable[[dict[str, Any]], str]:
    def feature(row: dict[str, Any]) -> str:
        return _yes(KEYWORD_RE[vertical], row["query"])

    feature.__doc__ = f"Any {vertical} keyword in the request."
    return feature


def kw_vertical(row: dict[str, Any]) -> str:
    """The one vertical whose keywords appear, or none, or mixed when several do."""
    hits = [v for v, pattern in KEYWORD_RE.items() if pattern.search(row["query"])]
    return hits[0] if len(hits) == 1 else "none" if not hits else "mixed"


def length(row: dict[str, Any]) -> str:
    n = len(row["query"].split())
    return "short" if n <= 12 else "medium" if n <= 40 else "long"


def multi_part(row: dict[str, Any]) -> str:
    """More than one thing asked: several questions or sentences."""
    q = row["query"]
    sentences = len([s for s in re.split(r"[.?!]+\s", q) if len(s.split()) > 2])
    return "yes" if q.count("?") >= 2 or sentences >= 3 else "no"


FEATURES: dict[str, Callable[[dict[str, Any]], str]] = {
    "url": url,
    "has_url": has_url,
    "url_target": url_target,
    "page_ref": page_ref,
    "site_ref": site_ref,
    "ui_action": ui_action,
    "commerce": commerce,
    "fresh": fresh,
    "time_span": time_span,
    "plural": plural,
    "fanout": fanout,
    "output": output,
    "verb": verb,
    "question_type": question_type,
    **{f"kw_{v}": _kw(v) for v in KEYWORDS},
    "kw_vertical": kw_vertical,
    "length": length,
    "multi_part": multi_part,
    "verb_any": verb_any,
    "conversational": conversational,
    "task_steps": task_steps,
}
