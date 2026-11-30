"""The browse override of :mod:`.tool_choice`: when an extract decision should be browse."""

from __future__ import annotations

import re

from web_router.routing.data_driven_v2.features import IGNORE, ROOT_PATH_RE, UI_ACTION_RE

# ---- Browse override ----
# The table sends a request to extract whenever its URL is not a site root. That misroutes requests that ask to find
# something by using a site, from its root or a section ("open https://cpsc.gov/Recalls and find the recall for X"):
# on a held-out set it sent about a quarter of Browse tasks to extract. The override flips extract to browse when
# the request has a find / look-up intent, or asks to use the site's search, filters or menu, and its URL is a site
# root or a short section path. A leaf page (long slug, id, .html) and a file (.pdf, .xlsx ...) stay extract. On
# held-out data it raised Browse recall without lowering tool-choice F1 on public benchmarks.
_OVR_URL_RE = re.compile(r"https?://[^/\s?#]+(?P<path>/[^\s?#]*)?(?P<query>\?\S*)?", IGNORE)
_OVR_FILE_RE = re.compile(r"\.(pdf|docx?|xlsx?|csv|pptx?|txt|json|xml|zip)$|/download|filename=", IGNORE)
_OVR_LEAF_EXT_RE = re.compile(r"\.(s?html?|php|aspx?|jsp|cfm)$", IGNORE)
_OVR_NAV_RE = re.compile(
    r"\b(find|locate|look\s+up|look\s+for|search\s+(for|the|its)|track\s+down|navigate|browse|dig\s+up|pull\s+up)\b",
    IGNORE,
)
_OVR_SITE_CUE_RE = re.compile(
    r"https?://|www\.|\b[\w-]+\.(com|org|net|io|gov|edu|co|ai|social|uk|de|fr)\b"
    r"|\b(site|website|portal|homepage|home page|page)\b",
    IGNORE,
)
_OVR_USE_SITE_RE = re.compile(
    r"\buse\s+(the|its|their)\s+(site'?s?\s+)?(search|filter|filters|menu|navigation|search\s+bar)\b"
    r"|\bsearch\s+(the|its)\s+(site|website|catalog|database|archive)\b|\bclick\s+through\b",
    IGNORE,
)


def url_scope(query: str) -> str:
    """none / site (its root) / section (a short listing path) / page (one leaf page) / file (a document)."""
    m = _OVR_URL_RE.search(query)
    if not m:
        return "none"
    path = (m.group("path") or "").rstrip(".,)")
    if _OVR_FILE_RE.search(path) or _OVR_FILE_RE.search(m.group("query") or ""):
        return "file"
    if ROOT_PATH_RE.match(path):
        return "site"
    segs = [s for s in path.strip("/").split("/") if s]
    last = segs[-1] if segs else ""
    leaf = (
        _OVR_LEAF_EXT_RE.search(last)
        or len(re.findall(r"[-_]", last)) >= 3
        or re.search(r"\d{4,}", path)
        or len(segs) >= 4
        or bool(m.group("query"))
    )
    return "page" if leaf else "section"


def browse_override(query: str) -> bool:
    """True when an extract decision should be browse: find something by using a site, from its root or a section."""
    intent = (_OVR_NAV_RE.search(query) and _OVR_SITE_CUE_RE.search(query)) or _OVR_USE_SITE_RE.search(query)
    intent = intent or UI_ACTION_RE.search(query)
    return bool(intent) and url_scope(query) in ("site", "section")
