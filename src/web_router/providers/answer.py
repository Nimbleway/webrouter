"""The answer method's base class and the helpers its backends share.

Kept apart so ``base.py`` stops growing.
"""

from __future__ import annotations

import abc
from typing import Any

from web_router.constants_answer import ANSWER_MARKER, MSG_ANSWER_FAILED
from web_router.exceptions import UnsupportedParameterError
from web_router.providers._safe_search import REFUSALS, refused_safe_search, served
from web_router.providers.base import _BaseProvider
from web_router.types import SearchRequest
from web_router.types_answer import AnswerRequest, AnswerResponse

__all__ = ["AnswerProvider"]

_DOMAIN_LISTS = frozenset({"include_domains", "exclude_domains"})


class AnswerProvider(_BaseProvider):
    """Base class for an answer backend: one question in, a written answer and its sources out.

    One request answers in one call, so unlike research there is no job: set
    :attr:`name` and :attr:`supported_parameters`, then implement
    :meth:`_answer` and :meth:`_aanswer`.
    """

    # -- What subclasses implement -------------------------------------------

    @abc.abstractmethod
    def _answer(self, request: AnswerRequest) -> AnswerResponse:
        """Ask the backend. The request is already validated; errors are wrapped for you."""

    @abc.abstractmethod
    async def _aanswer(self, request: AnswerRequest) -> AnswerResponse:
        """Async counterpart of :meth:`_answer`."""

    # -- What callers use ----------------------------------------------------

    def answer(self, request: AnswerRequest) -> AnswerResponse:
        """Validate the request, ask the backend, and wrap any backend failure."""
        self.validate(request)
        return served(self, request, self._bounded(lambda: self._answer(request), MSG_ANSWER_FAILED))

    async def aanswer(self, request: AnswerRequest) -> AnswerResponse:
        """Async counterpart of :meth:`answer`."""
        self.validate(request)
        return served(self, request, await self._abounded(lambda: self._aanswer(request), MSG_ANSWER_FAILED))

    def validate(self, request: AnswerRequest) -> None:
        """Raise :class:`UnsupportedParameterError` for any option this backend does not map, or a value it refuses."""
        self._reject_unmapped(request)
        if refused := self.refused_values(request):
            raise UnsupportedParameterError(self.name, refused, values=refused, detail=REFUSALS["safe_search"])

    @classmethod
    def refused_values(cls, request: AnswerRequest) -> dict[str, Any]:
        """A ``safe_search`` this backend maps but the request also sets another way; read keyless."""
        return refused_safe_search(cls, request)


def refuse_domain_pair(provider: str, request: AnswerRequest | SearchRequest, detail: str) -> None:
    """Raise :class:`UnsupportedParameterError` when ``request`` sets both domain lists.

    For a backend that takes one list or the other, never both; ``detail`` says so in its words.
    """
    if all(getattr(request, name) for name in _DOMAIN_LISTS):
        raise UnsupportedParameterError(provider, set(_DOMAIN_LISTS), detail=detail)


def cited_marker(answer: str, number: object) -> str | None:
    """The ``[number]`` marker when ``answer`` cites it, else ``None`` -- a source's ``Citation.field``."""
    marker = ANSWER_MARKER.format(number=number)
    return marker if number is not None and marker in answer else None
