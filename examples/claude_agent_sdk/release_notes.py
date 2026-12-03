# /// script
# requires-python = ">=3.11"
# dependencies = ["claude-agent-sdk==0.2.189", "webrouter==0.17.0"]
# ///
"""Use WebRouter with the Claude Agent SDK: find official release notes, read them, cite one fact."""

import asyncio
import os
import sys
from typing import Any

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ResultMessage,
    SdkMcpTool,
    ToolUseBlock,
    create_sdk_mcp_server,
    query,
    tool,
)

from web_router import AsyncWebRouter
from web_router.integrations.anthropic import WebRouterTools

# Any one of these lets the SDK reach a Claude model: Anthropic's API, Bedrock, Vertex AI or Foundry.
CLAUDE_CREDENTIALS = (
    "ANTHROPIC_API_KEY",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
)

QUESTION = (
    "Find the official What's New page for Python 3.14 on docs.python.org, then read the page itself. "
    "Cite one new feature it describes, quote the sentence that says so, and give the page URL."
)


def web_router_sdk_tools(web_tools: WebRouterTools) -> list[SdkMcpTool[Any]]:
    """WebRouter search and extract as Agent SDK tools, with WebRouter's definitions and executor."""

    def sdk_tool(definition: dict[str, Any]) -> SdkMcpTool[Any]:
        name = definition["name"]

        @tool(name, definition["description"], definition["input_schema"])
        async def run(args: dict[str, Any]) -> dict[str, Any]:
            return (await web_tools.acall(name, args)).event_fields()

        return run

    return [sdk_tool(d) for d in web_tools.definitions()]


async def main() -> None:
    if not any(os.environ.get(name) for name in CLAUDE_CREDENTIALS):
        sys.exit("Set ANTHROPIC_API_KEY (or Bedrock, Vertex or Foundry credentials) for the Claude model.")
    async with AsyncWebRouter() as router:
        # The page opens with a long table of contents; 20,000 characters reach the text after it.
        web_tools = WebRouterTools(router, max_results=5, document_chars=20_000)
        sdk_tools = web_router_sdk_tools(web_tools)
        options = ClaudeAgentOptions(
            system_prompt=web_tools.guide(),
            mcp_servers={"web_router": create_sdk_mcp_server("web_router", tools=sdk_tools)},
            tools=[],  # no built-in tools: Claude searches and reads only through WebRouter
            allowed_tools=[f"mcp__web_router__{t.name}" for t in sdk_tools],
            setting_sources=[],  # ignore local Claude Code settings and hooks
            strict_mcp_config=True,  # load no MCP server but this one
            max_turns=10,
        )
        failed = False
        async for message in query(prompt=QUESTION, options=options):
            failed |= show(message)
    if failed:
        sys.exit(1)


def show(message: object) -> bool:
    """Print each tool call the agent makes, then its answer and what Claude cost. True when the run failed."""
    if isinstance(message, AssistantMessage):
        for block in message.content:
            if isinstance(block, ToolUseBlock):
                print("Tool call:", block.name, block.input)
    elif isinstance(message, ResultMessage):
        print(f"Run failed: {message.subtype}" if message.is_error else message.result)
        if message.total_cost_usd is not None:
            print(f"Claude cost: ${message.total_cost_usd:.4f}")
        return message.is_error
    return False


if __name__ == "__main__":
    asyncio.run(main())
