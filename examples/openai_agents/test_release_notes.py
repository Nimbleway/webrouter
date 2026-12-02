# /// script
# requires-python = ">=3.11"
# dependencies = ["openai-agents==0.26.2", "webrouter==0.17.0"]
# ///
"""Offline checks for the Agents SDK tools: no model, no network. Run with uv."""

import json
import unittest

from agents import FunctionTool
from agents.tool_context import ToolContext
from release_notes import web_router_function_tools

from web_router import AsyncWebRouter, register_provider
from web_router.integrations.openai import WebRouterTools
from web_router.providers import SearchProvider
from web_router.types import SearchRequest, SearchResponse, SearchResult


class OfflineSearch(SearchProvider):
    """Answers every query with one fixed result, so the check needs no network."""

    name = "offline"
    supported_parameters = frozenset({"max_results"})

    def _search(self, request: SearchRequest) -> SearchResponse:
        result = SearchResult(url="https://docs.python.org/3/whatsnew/3.14.html", title="What's New In Python 3.14")
        return SearchResponse(provider=self.name, query=request.query, results=[result])

    async def _asearch(self, request: SearchRequest) -> SearchResponse:
        return self._search(request)


async def invoke(tool: FunctionTool, arguments: dict[str, object]) -> str:
    """Call a tool the way Runner does when the model asks for it."""
    payload = json.dumps(arguments)
    context = ToolContext(context=None, tool_name=tool.name, tool_call_id="call_1", tool_arguments=payload)
    return await tool.on_invoke_tool(context, payload)


class AgentsToolTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        register_provider(OfflineSearch.name, OfflineSearch)
        self.router = AsyncWebRouter(use_environment=False)
        self.tools = WebRouterTools(self.router, provider=OfflineSearch.name, extract_provider="httpx", max_results=5)
        self.search, self.extract = web_router_function_tools(self.tools)

    async def asyncTearDown(self) -> None:
        await self.router.aclose()

    def test_the_sdk_accepts_both_tools_with_strict_schemas_and_webrouter_descriptions(self) -> None:
        described = {d["name"]: d["description"] for d in self.tools.definitions()}
        self.assertEqual({t.name: t.description for t in (self.search, self.extract)}, described)
        self.assertTrue(self.search.strict_json_schema and self.extract.strict_json_schema)
        self.assertEqual(self.search.params_json_schema["required"], ["query"])
        self.assertEqual(self.extract.params_json_schema["required"], ["urls"])

    async def test_search_returns_the_webrouter_rendering(self) -> None:
        content = await invoke(self.search, {"query": "Python 3.14 what's new"})

        rendered = json.loads(content)
        self.assertEqual(rendered["results"][0]["url"], "https://docs.python.org/3/whatsnew/3.14.html")
        self.assertNotIn("raw", rendered)

    async def test_a_private_url_is_refused_before_anything_is_sent(self) -> None:
        content = await invoke(self.extract, {"urls": ["http://169.254.169.254/latest/meta-data"]})

        failure = json.loads(content)["failures"][0]
        self.assertEqual((failure["url"], failure["kind"]), ("http://169.254.169.254/latest/meta-data", "refused"))


if __name__ == "__main__":
    unittest.main()
