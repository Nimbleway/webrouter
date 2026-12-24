"""What the LangChain tools share: the input models the model fills in, and the router and error handling.

Kept apart from :mod:`web_router.integrations.langchain`, which re-exports the
input models; importing either needs langchain-core.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from functools import partial
from inspect import get_annotations
from typing import TYPE_CHECKING, Any, Final, Literal, TypeVar, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from web_router.client import AsyncWebRouter, WebRouter
from web_router.constants import (
    EXTRA_LANGCHAIN,
    INTEGRATION_EXTRACT_MAX_URLS,
    INTEGRATION_EXTRACT_URLS_DESCRIPTION,
    INTEGRATION_RESULT_CHARS,
    INTEGRATION_SEARCH_QUERY_DESCRIPTION,
    MSG_LANGCHAIN_NOT_INSTALLED,
)
from web_router.constants_answer import INTEGRATION_ANSWER_QUERY_DESCRIPTION
from web_router.integrations._messages import INTEGRATION_TIMEOUT, MSG_DID_NOT_RUN
from web_router.integrations._plan import Planned, failed, failed_text, planned_extract
from web_router.integrations.errors import TOOL_FAILURES
from web_router.routing.url_policy import UrlPolicy, url_check
from web_router.types_vendor import VendorNames, vendor_names

try:
    from langchain_core.tools import BaseTool, ToolException
except ImportError as exc:  # pragma: no cover - exercised by the import-without-extras CI job
    raise ImportError(MSG_LANGCHAIN_NOT_INSTALLED.format(extra=EXTRA_LANGCHAIN)) from exc

T = TypeVar("T")

_PROVIDER_NAMES: Final = {"vendor": "provider", "vendor_options": "provider_options"}
"""Each vendor name's provider field, which alone holds the value."""


class SearchInput(BaseModel):
    """What the model supplies to :class:`WebRouterSearch`."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, description=INTEGRATION_SEARCH_QUERY_DESCRIPTION)


class ExtractInput(BaseModel):
    """What the model supplies to :class:`WebRouterExtract`."""

    model_config = ConfigDict(extra="forbid")

    urls: list[str] = Field(
        min_length=1, max_length=INTEGRATION_EXTRACT_MAX_URLS, description=INTEGRATION_EXTRACT_URLS_DESCRIPTION
    )


class AnswerInput(BaseModel):
    """What the model supplies to :class:`WebRouterAnswer`."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, description=INTEGRATION_ANSWER_QUERY_DESCRIPTION)


class _WebRouterTool(BaseTool):
    """The router, the provider and the error handling every tool shares."""

    router: WebRouter | None = Field(default=None, exclude=True)
    """Serves the sync calls. Left unset, the tool builds a default one on first use."""

    async_router: AsyncWebRouter | None = Field(default=None, exclude=True)
    """Serves the async calls when given; without one they run the sync router on a worker thread."""

    provider: str | None = None
    """The backend every call goes to; unset, the router's default -- ``auto`` unless it was built with one."""

    vendor: str | None = Field(default=None, exclude=True)
    """The other name for ``provider``: one value, under whichever name it is read, assigned or defaulted."""

    vendor_options: dict[str, Any] | None = Field(default=None, exclude=True)
    """The other name for ``provider_options``, on the same terms."""

    timeout: float | None = INTEGRATION_TIMEOUT
    """Seconds each call may take; past it, the model reads a ``timeout`` failure. ``None`` lifts it."""

    response_format: Literal["content", "content_and_artifact"] = "content_and_artifact"

    handle_tool_error: bool = True

    handle_validation_error: bool | str | Callable[..., str] | None = True
    """Input that breaks the schema -- a missing field, an extra one -- reaches the model as what was wrong."""

    @model_validator(mode="before")
    @classmethod
    def _by_vendor_name(cls, data: Any) -> Any:
        """A vendor name's argument or class default moved to the provider field; both names raise ``TypeError``."""
        if not isinstance(data, dict):
            return data
        names = cast("VendorNames[str]", {key: data[key] for key in VendorNames.__annotations__ if key in data})
        vendor_names(data.get("provider"), data.get("provider_options"), names)
        kept = {key: value for key, value in data.items() if key not in names}
        for new, old in _PROVIDER_NAMES.items():
            if new in data and kept.get(old) is None:
                kept[old] = data[new]
            elif old not in kept and cls._defaulted_as(new, old):
                kept[old] = cls.model_fields[new].get_default(call_default_factory=True)
        return kept

    @classmethod
    def _defaulted_as(cls, new: str, old: str) -> bool:
        """Whether the nearest class to declare the option named it ``new``, so that name's default is in force."""
        declared = (name for base in cls.__mro__ for name in get_annotations(base) if name in (new, old))
        return next(declared) == new

    if not TYPE_CHECKING:  # hidden from type checkers, which would read every unknown attribute as fine

        def __getattribute__(self, name: str) -> Any:
            return super().__getattribute__(_PROVIDER_NAMES.get(name, name))

        def __setattr__(self, name: str, value: Any) -> None:
            super().__setattr__(_PROVIDER_NAMES.get(name, name), value)

    def model_post_init(self, context: Any, /) -> None:
        super().model_post_init(context)
        if self.handle_validation_error is True:  # LangChain's own text names no field: ours says which and why
            self.handle_validation_error = partial(_did_not_run, self.name)

    def _sync_router(self) -> WebRouter:
        if self.router is None:
            self.router = WebRouter()
        return self.router

    def _planned(self, urls: list[str], url_policy: UrlPolicy | None) -> Planned:
        """An extract of the URLs ``url_policy`` admits; when it refuses every one, what the model reads is raised."""
        planned = planned_extract(self.name, urls, url_check(url_policy))
        if isinstance(planned, str):
            raise ToolException(planned)
        return planned

    def _guarded(self, call: Callable[[], T], planned: Planned | None = None) -> T:
        """``call()``, with a backend failure or a call out of time raised as the short message the model reads."""
        try:
            return call()
        except TOOL_FAILURES as exc:
            raise self._failed(exc, planned) from exc

    async def _aguarded(self, call: Awaitable[T], planned: Planned | None = None) -> T:
        """:meth:`_guarded` for an awaited call."""
        try:
            return await call
        except TOOL_FAILURES as exc:
            raise self._failed(exc, planned) from exc

    def _failed(self, exc: BaseException, planned: Planned | None) -> ToolException:
        """What the model reads: the Claude and OpenAI tools' text, from the error's fields, never the vendor's."""
        limit = getattr(self, "result_chars", INTEGRATION_RESULT_CHARS)
        return ToolException(failed(planned, exc, limit) if planned else failed_text(self.name, exc, limit))


def _did_not_run(tool: str, exc: ValidationError) -> str:
    """The schema's complaints, one per field, as the Claude and OpenAI tools say theirs."""
    why = "; ".join(f"`{'.'.join(map(str, e['loc'])) or 'input'}`: {e['msg'].lower()}" for e in exc.errors())
    return MSG_DID_NOT_RUN.format(tool=tool, why=why + ".")


__all__ = ["AnswerInput", "BaseTool", "ExtractInput", "SearchInput", "_WebRouterTool"]
