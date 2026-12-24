"""You.com provider over its MCP endpoint, which needs no credential.

This is a different service from :mod:`web_router.providers.you`, not a mode of
it: the REST search API at ``ydc-index.io`` is paid and returns 402 without a
key, while ``api.you.com/mcp/free`` is open. The transport differs too
-- JSON-RPC wrapped in server-sent events rather than a plain JSON body, carried
by :class:`~web_router.providers._mcp.McpSearchMixin`.

What it returns, once unwrapped, is the same payload shape the REST API sends,
so this subclasses :class:`YouProvider` for normalization, and for the options
it accepts and the values it refuses, and overrides the transport and how the
request is spelled. A change to You.com's result shape then lands in both at once.

Install with the ``search`` extra -- it needs ``httpx`` and
nothing else.
"""

from __future__ import annotations

import json
from typing import Any, ClassVar

from web_router.constants import (
    MSG_MCP_NO_RESULT,
    PROVIDER_YOU_MCP,
    YOU_MCP_BASE_URL,
    YOU_MCP_SEARCH_PATH,
    YOU_MCP_SEARCH_TOOL,
)
from web_router.constants_you import (
    MSG_YOU_MCP_OPTIONS,
    MSG_YOU_MCP_QUERY_TOO_LONG,
    MSG_YOU_MCP_SITE_HOST,
    YOU_FRESHNESS_FIELD,
    YOU_MCP_ARGUMENTS,
    YOU_MCP_COUNTRY,
    YOU_MCP_LANGUAGE,
    YOU_MCP_PARAM_NAMES,
    YOU_MCP_QUERY_MAX_CHARS,
    YOU_MCP_QUERY_MAX_WORDS,
    YOU_MCP_UNCOUNTED,
    YOU_RECENCY,
)
from web_router.exceptions import ProviderError
from web_router.exceptions_typed import InvalidParameterError
from web_router.providers._language import language_tag
from web_router.providers._mcp import McpSearchMixin
from web_router.providers._search_text import DOMAIN_LISTS, check_query_size, site_operators, unsited_domains
from web_router.providers._utils import build_payload, mapped
from web_router.providers.you import YouProvider
from web_router.types import SearchDepth, SearchRequest


class YouMcpProvider(McpSearchMixin, YouProvider):
    """Routes searches to You.com's anonymous MCP endpoint.

    It maps what the REST provider maps: ``country``, ``locale``, ``include_domains``
    and ``exclude_domains`` travel in the query as ``loc:``, ``lang:``, ``site:``
    and ``-site:``, and the rest are the tool's arguments. It refuses what the REST
    provider refuses, and every ``search_depth`` but ``lite``, a domain that is not
    a host name, a query past You.com's limit, and a ``provider_options`` key the tool ignores.
    """

    name: ClassVar[str] = PROVIDER_YOU_MCP
    mcp_tool: ClassVar[str] = YOU_MCP_SEARCH_TOOL
    # Snippets alone, cut to one for lite: this endpoint extracts no highlights and no pages.
    depth_levels: ClassVar[frozenset[SearchDepth]] = frozenset({"lite"})
    refusal_reasons: ClassVar[dict[str, str]] = {
        **YouProvider.refusal_reasons,
        **dict.fromkeys(DOMAIN_LISTS, MSG_YOU_MCP_SITE_HOST),
    }

    base_url: ClassVar[str] = YOU_MCP_BASE_URL
    search_path: ClassVar[str] = YOU_MCP_SEARCH_PATH
    env_api_key: ClassVar[str | None] = None

    @classmethod
    def refused_options(cls, request: SearchRequest) -> dict[str, Any]:
        """The REST API's refusals, and a domain that cannot go into the query as ``site:`` or ``-site:``."""
        return {**super().refused_options(request), **unsited_domains(request)}

    def validate(self, request: SearchRequest) -> None:
        """Refuse a ``provider_options`` key the free endpoint would ignore, on top of the shared checks.

        Raises:
            InvalidParameterError: naming each such key. ``auto`` passes this backend over for it.
        """
        super().validate(request)
        if ignored := request.provider_options.keys() - YOU_MCP_ARGUMENTS:
            keys, allowed = (", ".join(sorted(names)) for names in (ignored, YOU_MCP_ARGUMENTS))
            raise InvalidParameterError("provider_options", MSG_YOU_MCP_OPTIONS.format(keys=keys, allowed=allowed))

    def _build_payload(self, request: SearchRequest) -> dict[str, Any]:
        payload = build_payload(
            request,
            YOU_MCP_PARAM_NAMES,
            query=self._query(request),
            **{YOU_FRESHNESS_FIELD: mapped(YOU_RECENCY, request.recency)},
        )
        # Measured on the payload, since provider_options may have replaced the query.
        # You.com counts what is left once it has stripped its operators, a run of whitespace as one space.
        counted = YOU_MCP_UNCOUNTED.sub(r"\1", str(payload["query"]))
        check_query_size(
            self.name,
            " ".join(counted.split()),
            chars=YOU_MCP_QUERY_MAX_CHARS,
            words=YOU_MCP_QUERY_MAX_WORDS,
            message=MSG_YOU_MCP_QUERY_TOO_LONG,
        )
        return payload

    def _unwrap(self, text: str, result: dict[str, Any]) -> dict[str, Any]:
        # A search with no hits answers the JSON object and then a plain-text
        # hint ("No results for ... Issue a new query"), so the text as a whole
        # is not JSON. Read the object and leave the hint.
        try:
            payload, _ = json.JSONDecoder().raw_decode(text.lstrip()) if text else (None, 0)
        except json.JSONDecodeError as exc:
            raise ProviderError(self.name, MSG_MCP_NO_RESULT, original=exc) from exc
        if not isinstance(payload, dict):
            raise ProviderError(self.name, MSG_MCP_NO_RESULT)
        return payload

    @staticmethod
    def _query(request: SearchRequest) -> str:
        operators = [
            *site_operators(None, request.exclude_domains),
            *site_operators(request.include_domains, joiner=" "),
        ]
        if request.locale and (language := language_tag(request.locale)):
            operators.append(YOU_MCP_LANGUAGE.format(language=language))
        if request.country:
            operators.append(YOU_MCP_COUNTRY.format(country=request.country.upper()))
        return " ".join([request.query, *operators])
