"""What the LangChain tools share: the input models the model fills in, and the router and error handling.

Kept apart from :mod:`web_router.integrations.langchain`, which re-exports the
input models; importing either needs langchain-core.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from functools import partial
from typing import TYPE_CHECKING, Any, Final, Literal, Self, TypeVar, cast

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

MSG_VENDOR_DEFAULT: Final = "{tool} declares {name!r}: set provider or provider_options there instead."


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


def _as_provider_names(data: dict[str, Any]) -> dict[str, Any]:
    """``data`` with each vendor name's value moved to its provider name; both names of one raise ``TypeError``."""
    names = cast("VendorNames[str]", {key: data[key] for key in VendorNames.__annotations__ if key in data})
    vendor_names(data.get("provider"), data.get("provider_options"), names)
    kept = {key: value for key, value in data.items() if key not in names}
    for new, old in _PROVIDER_NAMES.items():
        if new in data and kept.get(old) is None:
            kept[old] = data[new]
    return kept


class _WebRouterTool(BaseTool):
    """The router, the provider and the error handling every tool shares."""

    router: WebRouter | None = Field(default=None, exclude=True)
    """Serves the sync calls. Left unset, the tool builds a default one on first use."""

    async_router: AsyncWebRouter | None = Field(default=None, exclude=True)
    """Serves the async calls when given; without one they run the sync router on a worker thread."""

    provider: str | None = None
    """The backend every call goes to; unset, the router's default -- ``auto`` unless it was built with one."""

    timeout: float | None = INTEGRATION_TIMEOUT
    """Seconds each call may take; past it, the model reads a ``timeout`` failure. ``None`` lifts it."""

    response_format: Literal["content", "content_and_artifact"] = "content_and_artifact"

    handle_tool_error: bool = True

    handle_validation_error: bool | str | Callable[..., str] | None = True
    """Input that breaks the schema -- a missing field, an extra one -- reaches the model as what was wrong."""

    if TYPE_CHECKING:  # no fields: annotated so that a constructor call naming them type-checks
        vendor: str | None = None
        vendor_options: dict[str, Any] | None = None
    else:

        @property
        def vendor(self):
            """The other name for ``provider``."""
            return self.provider

        @vendor.setter
        def vendor(self, value):
            self.provider = value

        @property
        def vendor_options(self):
            """The other name for ``provider_options``."""
            return self.provider_options

        @vendor_options.setter
        def vendor_options(self, value):
            self.provider_options = value

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        for name in _PROVIDER_NAMES:
            if name in cls.__dict__:  # a default here would hide the property and reach no call
                raise TypeError(MSG_VENDOR_DEFAULT.format(tool=cls.__name__, name=name))

    @model_validator(mode="before")
    @classmethod
    def _by_vendor_name(cls, data: Any) -> Any:
        """A vendor name's argument moved to the provider field."""
        return _as_provider_names(data) if isinstance(data, dict) else data

    def model_copy(self, *, update: Mapping[str, Any] | None = None, deep: bool = False) -> Self:
        """pydantic's copy, with ``update`` taking the vendor names too."""
        named = None if update is None else _as_provider_names(dict(update))
        return super().model_copy(update=named, deep=deep)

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
