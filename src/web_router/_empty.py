"""An answer nobody could use: what a chain holds while it asks the next backend, and what a cache never keeps.

Apart from the chains so the cache shares the rule without loading a provider.
"""

from __future__ import annotations

from web_router.types import ExtractedDocument, ExtractResponse, SearchResponse
from web_router.types_answer import AnswerResponse


def empty_search(response: SearchResponse) -> bool:
    """No results and no answer: nothing a caller could use."""
    return not response.results and not (response.answer or "").strip()


def empty_page(document: ExtractedDocument) -> bool:
    """A blank page, whatever its status."""
    return not document.content.strip()


def empty_extract(response: ExtractResponse) -> bool:
    """Every document blank. One with text makes the answer usable, as a partial fetch is."""
    return all(empty_page(document) for document in response.documents)


def empty_answer(response: AnswerResponse) -> bool:
    """A blank written answer: nothing a caller could use."""
    return not (response.answer or "").strip()


def empty_response(response: object) -> bool:
    """Whether ``response`` is an empty answer, the kind a one-call chain holds while it goes on; a job never is."""
    if isinstance(response, SearchResponse):
        return empty_search(response)
    if isinstance(response, ExtractResponse):
        return empty_extract(response)
    return isinstance(response, AnswerResponse) and empty_answer(response)
