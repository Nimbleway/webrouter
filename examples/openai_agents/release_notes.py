# /// script
# requires-python = ">=3.11"
# dependencies = ["openai-agents==0.26.2", "webrouter==0.17.0"]
# ///
"""Use WebRouter with the OpenAI Agents SDK: find official release notes, read them, cite one fact."""

import asyncio
import os
import sys

from agents import Agent, FunctionTool, Runner, ToolCallItem, function_tool

from web_router import AsyncWebRouter
from web_router.integrations.openai import WebRouterTools

QUESTION = (
    "Find the official What's New page for Python 3.14 on docs.python.org, then read the page itself. "
    "Cite one new feature it describes, quote the sentence that says so, and give the page URL."
)


def web_router_function_tools(tools: WebRouterTools) -> list[FunctionTool]:
    """WebRouter search and extract as Agents SDK tools, run by WebRouter's own executor."""

    @function_tool
    async def web_router_search(query: str) -> str:
        """Search the web. Returns compact results with titles, URLs and snippets."""
        return (await tools.acall("web_router_search", {"query": query})).content

    @function_tool
    async def web_router_extract(urls: list[str]) -> str:
        """Read one or more web pages and return their text."""
        return (await tools.acall("web_router_extract", {"urls": urls})).content

    return [web_router_search, web_router_extract]


async def main() -> None:
    if not os.environ.get("OPENAI_API_KEY"):
        sys.exit("Set OPENAI_API_KEY for the OpenAI model. WebRouter search and extraction need no key.")
    async with AsyncWebRouter() as router:
        tools = WebRouterTools(router, max_results=5)
        agent = Agent(name="Release notes reader", instructions=tools.guide(), tools=web_router_function_tools(tools))
        result = await Runner.run(agent, QUESTION)

    calls = [item.raw_item.name for item in result.new_items if isinstance(item, ToolCallItem)]
    print("Tool calls:", ", ".join(calls))
    print(result.final_output)


if __name__ == "__main__":
    asyncio.run(main())
