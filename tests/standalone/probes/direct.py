"""Direct library use in the clean venv: sync and async calls, fallback, failure, keyless routing, framework imports.

The backends are in-memory providers registered through the public registry, so no call leaves the process;
``netguard`` logs any attempt that would. Prints one JSON object (see ``_shared.emit``).
"""

from __future__ import annotations

import asyncio
import importlib
from typing import Any

from _shared import emit, environment, loaded_forbidden_modules

from web_router import AsyncWebRouter, Budget, ProviderError, WebRouter, register_provider
from web_router.providers.auto import AutoExtractProvider, AutoProvider
from web_router.providers.base import SearchProvider
from web_router.types import NORMALIZED_PARAMETERS, SearchRequest, SearchResponse, SearchResult

FRAMEWORK_MODULES = (
    "web_router.integrations.anthropic",
    "web_router.integrations.openai",
    "web_router.integrations.langchain",
)


class Standalone(SearchProvider):
    name = "standalone"
    supported_parameters = NORMALIZED_PARAMETERS

    def _respond(self, request: SearchRequest) -> SearchResponse:
        result = SearchResult(url="https://example.com/", title="Example", content="hello")
        return SearchResponse(provider=self.name, query=request.query, results=[result])

    def _search(self, request: SearchRequest) -> SearchResponse:
        return self._respond(request)

    async def _asearch(self, request: SearchRequest) -> SearchResponse:
        return self._respond(request)


class Broken(Standalone):
    name = "broken"

    def _search(self, request: SearchRequest) -> SearchResponse:
        raise ProviderError(self.name, "HTTP 500: standalone check")

    async def _asearch(self, request: SearchRequest) -> SearchResponse:
        raise ProviderError(self.name, "HTTP 500: standalone check")


def _chain(*names: str) -> dict[str, Any]:
    return {"auto": {"chain": list(names)}}


def _failure(router: WebRouter) -> str:
    try:
        router.search("standalone check")
    except Exception as error:
        return type(error).__name__
    return "no error"


def sync_calls() -> dict[str, Any]:
    answered = WebRouter("standalone").search("standalone check", budget=Budget(time_limit_s=30))
    fallback = WebRouter(provider_config=_chain("broken", "standalone")).search("standalone check")
    return {
        "search": [answered.provider, [str(url) for url in answered.urls]],
        "fallback": fallback.provider,
        "failure": _failure(WebRouter(provider_config=_chain("broken"))),
    }


async def async_calls() -> dict[str, Any]:
    answered = await AsyncWebRouter("standalone").search("standalone check", budget=Budget(time_limit_s=30))
    fallback = await AsyncWebRouter(provider_config=_chain("broken", "standalone")).search("standalone check")
    return {"search": [answered.provider, [str(url) for url in answered.urls]], "fallback": fallback.provider}


def framework_imports() -> dict[str, str]:
    """``ok``, or ``needs extra`` when the module refuses with an ImportError that says how to install it."""
    outcome = {}
    for module in FRAMEWORK_MODULES:
        try:
            importlib.import_module(module)
            outcome[module] = "ok"
        except ImportError as error:
            outcome[module] = "needs extra" if "--extra" in str(error) else f"ImportError: {error}"
    return outcome


def main() -> None:
    register_provider("standalone", Standalone)
    register_provider("broken", Broken)
    emit(
        {
            "environment": environment(),
            "sync": sync_calls(),
            "async": asyncio.run(async_calls()),
            "keyless": {
                "search": [name for name, _ in AutoProvider.default_chain()],
                "extract": [name for name, _ in AutoExtractProvider.default_chain()],
            },
            "framework_imports": framework_imports(),
            "forbidden_modules": loaded_forbidden_modules(),
        }
    )


if __name__ == "__main__":
    main()
