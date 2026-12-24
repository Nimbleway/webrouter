"""The answer method's base class and the helpers its backends share.

Kept apart so ``base.py`` stops growing.
"""

from __future__ import annotations

import abc
from collections.abc import Mapping
from typing import Any, ClassVar

from web_router.constants_answer import ANSWER_MARKER, MSG_ANSWER_FAILED
from web_router.exceptions import UnsupportedParameterError
from web_router.providers._safe_search import REFUSALS, refused_safe_search
from web_router.providers._safe_search_served import served
from web_router.providers.base import _BaseProvider
from web_router.types_answer import AnswerRequest, AnswerResponse

__all__ = ["AnswerProvider"]


class AnswerProvider(_BaseProvider):
    """Base class for an answer backend: one question in, a written answer and its sources out.

    One request answers in one call, so unlike research there is no job: set
    :attr:`name` and :attr:`supported_parameters`, then implement
    :meth:`_answer` and :meth:`_aanswer`.
    """

    refusal_reasons: ClassVar[Mapping[str, str]] = {}
    """Option -> why :meth:`refused_options` refuses a value of it, said in the error after the value."""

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
            raise UnsupportedParameterError(self.name, refused, values=refused, detail=self.why_refused(refused))

    @classmethod
    def refused_values(cls, request: AnswerRequest) -> dict[str, Any]:
        """The options it maps set to a value it will not serve, by name; read keyless, so ``auto`` leaves it out."""
        return {**cls.refused_options(request), **refused_safe_search(cls, request)}

    @classmethod
    def refused_options(cls, request: AnswerRequest) -> dict[str, Any]:
        """The backend's own refusals for :meth:`refused_values`, by name; none by default."""
        return {}

    @classmethod
    def why_refused(cls, refused: Mapping[str, Any]) -> str:
        """Why it will not serve the ``refused`` values, in its words."""
        reasons = {**REFUSALS, **cls.refusal_reasons}
        return " ".join(dict.fromkeys(reasons[name] for name in sorted(refused) if name in reasons))


def cited_marker(answer: str, number: object) -> str | None:
    """The ``[number]`` marker when ``answer`` cites it, else ``None`` -- a source's ``Citation.field``."""
    marker = ANSWER_MARKER.format(number=number)
    return marker if number is not None and marker in answer else None
