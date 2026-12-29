"""The addresses an ``extract`` call sends to a Gateway, and the caller's own spelling of each in the answer.

A vendor takes an address with no scheme, or with spaces around it, and a direct call passes it on as given. A Gateway
refuses the whole request for one such address, so each is sent as a full URL.
"""

from __future__ import annotations

from typing import TypeVar

from web_router.client_requests import PreparedExtract, build_extract_request
from web_router.exceptions_typed import InvalidParameterError
from web_router.routing.url_policy import any_web_url
from web_router.types import ExtractedDocument, ExtractFailure, ExtractFormat, ExtractRequest, ExtractResponse
from web_router.types_errors import ERROR_KIND_BAD_REQUEST

_AnswerT = TypeVar("_AnswerT", ExtractedDocument, ExtractFailure)


def _full(url: str) -> str:
    """``url`` with ``https://`` when it names no scheme; one naming another scheme was refused before this."""
    bare = url.strip()
    return bare if bare.lower().startswith(("http://", "https://")) else f"https://{bare}"


class GatewayExtract(PreparedExtract):
    """A prepared extract whose request goes to a Gateway."""

    def sent(self) -> ExtractRequest:
        return self.request.model_copy(update={"urls": [_full(url) for url in self.request.urls]})

    def with_failures(self, response: ExtractResponse) -> ExtractResponse:
        """``response`` with its pages and failures named as the caller spelled them, and the URLs refused here."""
        spelled: dict[str, list[str]] = {}
        for url in self.request.urls:
            spelled.setdefault(_full(url), []).append(url)

        def named(answer: _AnswerT) -> _AnswerT:
            names = spelled.get(answer.url, [answer.url])
            # Two spellings of one address are two answers, each with its own.
            return answer.model_copy(update={"url": names.pop(0) if len(names) > 1 else names[0]})

        documents = [named(document) for document in response.documents]
        failures = [named(failure) for failure in response.failures]
        return super().with_failures(response.model_copy(update={"documents": documents, "failures": failures}))


def gateway_extract(urls: str | list[str], format: ExtractFormat | None) -> GatewayExtract:
    """The call's request, screened as a direct one is: a URL no vendor could fetch fails alone, before it is sent.

    One with no host, such as a blank line, fails alone too: a direct call leaves it to the vendor.
    """
    screened = build_extract_request(urls, format=format, provider_options=None)
    whys = [(url, any_web_url(_full(url))) for url in screened.request.urls]
    hostless = [ExtractFailure(url=url, error=f"{why}.", kind=ERROR_KIND_BAD_REQUEST) for url, why in whys if why]
    kept = [url for url, why in whys if not why]
    if not kept:
        raise InvalidParameterError("urls", hostless[0].error)
    request = screened.request.model_copy(update={"urls": kept})
    return GatewayExtract(request, screened.original_urls, [*screened.refused, *hostless])
