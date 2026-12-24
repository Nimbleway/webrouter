"""An extract's pages and the cache: what each is keyed by, which URL each live page answers, and the merged response.

Shared by both routers, whose own code (:mod:`web_router.client_caching`) reads the store and runs the live call.
"""

from __future__ import annotations

from dataclasses import replace
from time import monotonic
from typing import Any, cast

from web_router.cache.cache import Cache
from web_router.cache.caller import marked
from web_router.cache.lookup import CacheLookup
from web_router.cache.served import as_keyed, request_params, served_page
from web_router.constants_cache import CACHE_PROVIDER, CACHE_REASON_UNMATCHED
from web_router.constants_cost import COST_CACHED
from web_router.providers._url_match import bare_url, owners
from web_router.types import ExtractedDocument, ExtractFailure, ExtractResponse
from web_router.types_cache_info import CacheInfo
from web_router.types_cost import CostSource


def page_params(chain: Any, request: Any) -> tuple[list[dict[str, Any]], str]:
    """One set of params per URL, keyed under the format the backend returns when the call names none."""
    params = request_params(chain, request)
    params.pop("urls")
    params["format"] = resolved = chain.format_of(request)
    return [{**params, "url": url} for url in request.urls], resolved


def missed_pages(request: Any, looked: list[CacheLookup]) -> tuple[list[int], Any]:
    """The positions of the URLs the cache does not hold, and ``request`` for those alone."""
    misses = [index for index, one in enumerate(looked) if not one.hit]
    return misses, request.model_copy(update={"urls": [request.urls[index] for index in misses]})


def stored_under(
    cache: Cache,
    looked: list[CacheLookup],
    params: list[dict[str, Any]],
    index: int,
    page: ExtractedDocument,
    resolved: str,
) -> CacheLookup:
    """Where a live page is stored: under the format it came back in, which is the one asked for but need not be."""
    one = looked[index]
    if one.key is None or page.format is None or page.format == resolved:
        return one
    return replace(one, key=cache.keyed("extract", {**params[index], "format": page.format}).key)


def paired(urls: list[str], misses: list[int], live: ExtractResponse | None) -> dict[int, ExtractedDocument]:
    """Each live page with the position of the URL it was fetched for.

    A vendor may give a page back under its own spelling of the URL (``https://example.com/`` for
    ``https://example.com``), so a page is matched as the key spells it, then by the one rule every extract path
    reads a rewritten URL through (:func:`~web_router.providers._url_match.owners`). A page that cannot be told to be
    one URL's is matched to none: it is returned and never stored, since a wrong match is a wrong hit later.
    """
    if live is None:
        return {}
    asked: dict[str, list[int]] = {}
    for index in misses:
        asked.setdefault(as_keyed(urls[index]), []).append(index)
    failed = [as_keyed(failure.url) for failure in live.failures]
    named = [as_keyed(page.url) for page in live.documents]
    owned = owners(named, list(asked), also_claimed=failed)
    doubted = _doubted(asked, owned, named)
    pairs: dict[int, ExtractedDocument] = {}
    for page, owner in zip(live.documents, owned, strict=True):
        waiting = [index for index in asked.get(owner or "", ()) if index not in pairs]
        if waiting and owner not in doubted:
            pairs[waiting[0]] = page
    return dict(sorted(pairs.items()))


def _doubted(asked: dict[str, list[int]], owned: list[str | None], named: list[str]) -> set[str]:
    """The URLs whose pages may be another's: a vendor that drops a trailing slash, say, gives two pages one name.

    That shows as a URL with no page beside one with more pages than it was asked for, or one the vendor may have
    rewritten it into. A failure proves nothing here: a URL no page is named for is reported failed either way.
    A page ``named`` with a hash route is doubted only beside a pageless URL of the same route: a vendor may drop a
    route or respell it, never add one.
    """
    pageless = {(bare_url(url), _route(url)) for url in asked if url not in owned}
    if not pageless:
        return set()
    pages = {page for page, _ in pageless}

    def mistakable(url: str) -> bool:
        routed = "#" in url and url in named
        return (bare_url(url), _route(url)) in pageless if routed else bare_url(url) in pages

    return {url for url in asked if owned.count(url) > len(asked[url]) or mistakable(url)}


def _route(url: str) -> str:
    """``url``'s hash route as a vendor may respell it: any case, with or without a trailing slash."""
    return url.partition("#")[2].lower().rstrip("/")


def merged_pages(
    looked: list[CacheLookup],
    live: ExtractResponse | None,
    pairs: dict[int, ExtractedDocument],
    stored: dict[int, CacheInfo],
    started: float,
) -> ExtractResponse:
    """The pages in the order asked, a repeated URL as often as asked: each hit as the cache served it, each live
    page with its ``cache`` block, and any live page matched to no URL after them."""
    if live is None:
        return _all_hits([served_page(one) for one in looked], [], started)
    documents = [
        served_page(one) if one.hit else marked(pairs[index], stored.get(index) or one.info)
        for index, one in enumerate(looked)
        if one.hit or index in pairs
    ]
    claimed = {id(page) for page in pairs.values()}
    unmatched = CacheInfo(status="miss", reason=CACHE_REASON_UNMATCHED)
    documents += [marked(page, unmatched) for page in live.documents if id(page) not in claimed]
    return live.model_copy(update={"documents": documents})


def hits_only(
    urls: list[str], looked: list[CacheLookup], misses: list[int], exc: Exception, started: float
) -> ExtractResponse | None:
    """The pages the cache held, when fetching the rest failed: each of those a failure, as a live call reports it.
    None when it held none, and the failure is the call's."""
    if len(misses) == len(looked):
        return None
    known = {failure.url: failure for failure in getattr(exc, "url_failures", ())}
    failures = [known.get(url) or ExtractFailure.from_error(url, exc) for url in (urls[index] for index in misses)]
    return _all_hits([served_page(one) for one in looked if one.hit], failures, started)


def _all_hits(documents: list[ExtractedDocument], failures: list[ExtractFailure], started: float) -> ExtractResponse:
    return ExtractResponse(
        provider=CACHE_PROVIDER,
        documents=documents,
        failures=failures,
        elapsed_s=round(monotonic() - started, 6),
        cost_usd=0.0,
        cost_source=cast("CostSource", COST_CACHED),
    )
