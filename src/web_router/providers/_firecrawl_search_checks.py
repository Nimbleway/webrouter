"""What Firecrawl search checks on a request before sending it: a domain entry with a path, and the query's length.

Kept apart from :mod:`web_router.providers.firecrawl` so that file stays short.
"""

from __future__ import annotations

from web_router.constants_firecrawl import FIRECRAWL_QUERY_MAX_CHARS, MSG_FIRECRAWL_QUERY_TOO_LONG
from web_router.exceptions_typed import InvalidParameterError
from web_router.providers._search_text import DOMAIN_LISTS, site_operators
from web_router.types import SearchRequest


def domains_with_path(request: SearchRequest) -> dict[str, list[str]]:
    """Each domain list holding an entry with a ``/``, by name, for ``refused_options`` to report."""
    lists = {name: getattr(request, name) or [] for name in DOMAIN_LISTS}
    return {name: domains for name, domains in lists.items() if any("/" in domain for domain in domains)}


def check_query_length(request: SearchRequest) -> None:
    """Refuse a query past Firecrawl's limit once the domain lists are counted, before anything is sent.

    Raises:
        InvalidParameterError: for a query of more than :data:`FIRECRAWL_QUERY_MAX_CHARS` UTF-16 code units.
    """
    # This string is only measured, never sent: the lists go out as includeDomains and excludeDomains. Firecrawl
    # adds them to the query as site: operators, as built here, and finds nothing for a query past its limit.
    measured_query = " ".join([request.query, *site_operators(request.include_domains, request.exclude_domains)])
    # Firecrawl counts UTF-16 code units, so a character outside the BMP is two; len() would count it as one.
    length = len(measured_query.encode("utf-16-le", "surrogatepass")) // 2
    if length > FIRECRAWL_QUERY_MAX_CHARS:
        # InvalidParameterError is the refusal a budget counts nothing for and auto passes over; nothing was sent.
        raise InvalidParameterError(
            "query", MSG_FIRECRAWL_QUERY_TOO_LONG.format(chars=FIRECRAWL_QUERY_MAX_CHARS, length=length)
        )
