"""Gateway mode: what ``WebRouter(gateway_url=..., api_key=...)`` and its async twin become.

Such a router holds no vendor, cache or key: the constructor calls :func:`enter_gateway_mode` before it sets any up,
and the four web methods give their request to the transport. Every other public name, one added later included, is
refused until ``GATEWAY_ACCEPTS`` lists it. ``open_browser("local")`` alone runs here, on a direct router kept for it.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import aclosing, closing
from inspect import signature
from typing import Any, TypeVar

from web_router.client import AsyncWebRouter, WebRouter, _BaseRouter
from web_router.client_gateway_extract import GatewayExtract, gateway_extract
from web_router.client_gateway_provider import both_names, default_for, gateway_provider, well_formed
from web_router.client_gateway_transport import AsyncGatewayTransport, GatewayTransport
from web_router.client_live_data import _name_of_source
from web_router.client_requests import build_search_request
from web_router.constants_gateway import (
    ATTEMPT_HOOKS_BLOCK,
    GATEWAY_ACCEPTS,
    GATEWAY_MODE_NAMES,
    GATEWAY_MODE_OPTIONS,
    MSG_GATEWAY_BOTH,
    MSG_GATEWAY_LIVE_DATA_PROVIDER,
    MSG_GATEWAY_REFUSED,
    MSG_GATEWAY_SUBCLASS,
    PROVIDER_OBJECT,
    RETRY_KEY,
    SHARED_BUDGET_BLOCK,
)
from web_router.constants_live_data_any import MSG_LIVE_DATA_OTHER_BACKEND
from web_router.exceptions import ConfigurationError
from web_router.exceptions_gateway import NotInGatewayModeError
from web_router.providers.base import AsyncBrowserHandle, BrowserHandle
from web_router.routing.attempt_hooks import hooked
from web_router.routing.pool_bind import current_pool
from web_router.types import ExtractResponse, NormalizedRequest, Provider, SearchResponse, provider_name
from web_router.types_answer import AnswerResponse
from web_router.types_live_data import LiveDataResponse, LiveDataSource

_ModelT = TypeVar("_ModelT", SearchResponse, ExtractResponse, AnswerResponse, LiveDataResponse)
_Call = tuple[str, NormalizedRequest, type[_ModelT], str, float | None, str | None]
"""What a transport's ``call`` takes: method, request, response model, provider, timeout and retry key."""


def enter_gateway_mode(router: _BaseRouter[Any], options: Mapping[str, Any]) -> None:
    """Turn ``router``, on which nothing is set up yet, into its Gateway mode; ``options`` is its constructor's.

    Raises:
        ConfigurationError: for a URL or key a Gateway cannot be called with, or an option it cannot honour.
    """
    modes: dict[type, type[_GatewayWebRouter | _AsyncGatewayWebRouter]] = {
        WebRouter: _GatewayWebRouter,
        AsyncWebRouter: _AsyncGatewayWebRouter,
    }
    mode = modes.get(type(router))
    if mode is None:
        raise ConfigurationError(MSG_GATEWAY_SUBCLASS.format(name=type(router).__name__))
    if options["gateway_url"] is None or options["api_key"] is None:
        raise ConfigurationError(MSG_GATEWAY_BOTH)
    parameters = signature(_BaseRouter).parameters
    changed = [name for name, option in parameters.items() if options[name] is not option.default]
    refused = [f"{name}=" for name in changed if name not in GATEWAY_MODE_OPTIONS]
    _refuse(refused if isinstance(options["provider"], str) else [*refused, PROVIDER_OBJECT])
    router.default_provider = well_formed(provider_name(options["provider"]))
    router._config = {}  # WebRouter's own constructor still reads it
    router.__class__ = mode
    mode._connect(router, options["gateway_url"], options["api_key"])  # type: ignore[arg-type]


def _refuse(names: list[str]) -> None:
    if names:
        raise ConfigurationError(MSG_GATEWAY_REFUSED.format(names=", ".join(sorted(names))))


class _GatewayMode:
    """What the two routers share: the check every name and argument passes, and the call each method becomes."""

    default_provider: str

    def __getattribute__(self, name: str) -> Any:
        if not name.startswith("_") and name not in GATEWAY_MODE_NAMES and hasattr(type(self), name):
            raise NotInGatewayModeError(MSG_GATEWAY_REFUSED.format(names=name))
        return super().__getattribute__(name)

    def _given(self, method: str, args: tuple[Any, ...], options: dict[str, Any]) -> dict[str, Any]:
        """One call's arguments by name, bound as the direct method binds them; one the Gateway cannot honour raises."""
        direct = signature(getattr(WebRouter, method))
        given, read = both_names(method, direct.bind(self, *args, **options).arguments)
        accepted = GATEWAY_ACCEPTS[method]
        # A refused argument at its own default asks for nothing; ``is`` tells 0 from False. No data APIs are listed.
        harmless = {name: option.default for name, option in direct.parameters.items()} | {"data_apis": False}
        refused = [
            f"{method}({name}=)" for name in given if name not in accepted and given[name] is not harmless.get(name)
        ]
        if not isinstance(read["provider"], str | None):
            refused.append(PROVIDER_OBJECT)
        if method != "open_browser":  # it runs here, where both blocks hold as on a direct router
            blocks = {SHARED_BUDGET_BLOCK: current_pool(self) is not None, ATTEMPT_HOOKS_BLOCK: hooked()}
            refused += [name for name, in_force in blocks.items() if in_force]
        _refuse(refused)
        return {name: read[name] for name in read if name in accepted}

    def _provider(self, method: str, given: dict[str, Any]) -> str:
        named = given.pop("provider", None)
        return gateway_provider(method, default_for(method, self.default_provider) if named is None else named)

    def _search_call(self, args: tuple[Any, ...], options: dict[str, Any]) -> _Call[SearchResponse]:
        given = self._given("search", args, options)
        rest = self._provider("search", given), given.pop("timeout", None), given.pop(RETRY_KEY)
        return "search", build_search_request(provider_options=None, **given), SearchResponse, *rest

    def _extract_call(
        self, args: tuple[Any, ...], options: dict[str, Any]
    ) -> tuple[GatewayExtract, _Call[ExtractResponse]]:
        given = self._given("extract", args, options)
        provider, prepared = self._provider("extract", given), gateway_extract(given["urls"], given.get("format"))
        return prepared, ("extract", prepared.sent(), ExtractResponse, provider, given.get("timeout"), given[RETRY_KEY])

    def _answer_call(self, args: tuple[Any, ...], options: dict[str, Any]) -> _Call[AnswerResponse]:
        given = self._given("answer", args, options)
        rest = self._provider("answer", given), given.pop("timeout", None), given.pop(RETRY_KEY)
        return "answer", WebRouter._answer_request(provider_options=None, **given), AnswerResponse, *rest

    def _live_data_call(self, args: tuple[Any, ...], options: dict[str, Any]) -> _Call[LiveDataResponse]:
        """As on a direct call, the router's default never stands in: a source's name belongs to one vendor."""
        given = self._given("live_data", args, options)
        source, named = given["source"], given.get("provider")
        owner = source.provider if isinstance(source, LiveDataSource) else named
        if owner is None:
            raise ConfigurationError(MSG_GATEWAY_LIVE_DATA_PROVIDER.format(source=source))
        if named is not None and provider_name(named) != provider_name(owner):
            names = {"source": source.name, "owner": owner, "provider": provider_name(named)}
            raise ConfigurationError(MSG_LIVE_DATA_OTHER_BACKEND.format(**names))
        request = WebRouter._live_data_request(_name_of_source(source), given.get("inputs"), given.get("format"), None)
        return "live_data", request, LiveDataResponse, gateway_provider("live_data", owner), None, given[RETRY_KEY]

    def _local_browser(self, args: tuple[Any, ...], options: dict[str, Any]) -> dict[str, Any]:
        given = self._given("open_browser", args, options)
        self._provider("open_browser", given)
        return given


class _GatewayWebRouter(_GatewayMode, WebRouter):
    """A :class:`~web_router.WebRouter` in Gateway mode; each method takes the direct one's arguments."""

    def _connect(self, url: str, api_key: str) -> None:
        self._transport = GatewayTransport(url, api_key)
        self._browsers = WebRouter(Provider.LOCAL, cache=None)

    def search(self, *args: Any, **options: Any) -> SearchResponse:
        return self._transport.call(*self._search_call(args, options))

    def extract(self, *args: Any, **options: Any) -> ExtractResponse:
        prepared, call = self._extract_call(args, options)
        return prepared.with_failures(self._transport.call(*call))

    def answer(self, *args: Any, **options: Any) -> AnswerResponse:
        return self._transport.call(*self._answer_call(args, options))

    def live_data(self, *args: Any, **options: Any) -> LiveDataResponse:
        return self._transport.call(*self._live_data_call(args, options))

    def open_browser(self, *args: Any, **options: Any) -> BrowserHandle:
        return self._browsers.open_browser(Provider.LOCAL, **self._local_browser(args, options))

    def close(self) -> None:
        with closing(self._transport):  # closed also when a browser's release fails
            self._browsers.close()


class _AsyncGatewayWebRouter(_GatewayMode, AsyncWebRouter):
    """An :class:`~web_router.AsyncWebRouter` in Gateway mode."""

    def _connect(self, url: str, api_key: str) -> None:
        self._transport = AsyncGatewayTransport(url, api_key)
        self._browsers = AsyncWebRouter(Provider.LOCAL, cache=None)

    async def search(self, *args: Any, **options: Any) -> SearchResponse:
        return await self._transport.call(*self._search_call(args, options))

    async def extract(self, *args: Any, **options: Any) -> ExtractResponse:
        prepared, call = self._extract_call(args, options)
        return prepared.with_failures(await self._transport.call(*call))

    async def answer(self, *args: Any, **options: Any) -> AnswerResponse:
        return await self._transport.call(*self._answer_call(args, options))

    async def live_data(self, *args: Any, **options: Any) -> LiveDataResponse:
        return await self._transport.call(*self._live_data_call(args, options))

    async def open_browser(self, *args: Any, **options: Any) -> AsyncBrowserHandle:
        return await self._browsers.open_browser(Provider.LOCAL, **self._local_browser(args, options))

    async def aclose(self) -> None:
        async with aclosing(self._transport):
            await self._browsers.aclose()
