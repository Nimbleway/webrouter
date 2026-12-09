# Read release notes with the Claude Agent SDK and WebRouter

This example uses WebRouter with the [Claude Agent SDK](https://code.claude.com/docs/en/agent-sdk/overview). It turns WebRouter's search and extract tools into Agent SDK tools with `@tool` and serves them from an in-process MCP server. `query()` runs the agent loop. The agent finds the official Python 3.14 What's New page, reads it, and cites one new feature with the page URL.

Each tool takes its name, description and input schema from `WebRouterTools.definitions()` and runs through `WebRouterTools.acall()`. The agent reads the same compact results, URL checks and error text as the [Messages API and Managed Agents tools](https://docs.webrouter.net/integrations/claude#managed-agents-and-the-messages-api). `web_tools.guide()` is the system prompt. The options turn off Claude's built-in tools, so the agent searches and reads only through WebRouter. They also ignore your local Claude Code settings and any MCP server other than this one.

From the repository root, run with [uv](https://docs.astral.sh/uv/):

```sh
export ANTHROPIC_API_KEY=...
uv run examples/claude_agent_sdk/release_notes.py
```

The script pins `claude-agent-sdk` 0.2.189 and WebRouter 0.17.0. The SDK package installs the Claude Code CLI it runs on. It prints the agent's tool calls, its answer and the Claude cost.

The Claude model needs `ANTHROPIC_API_KEY`, or Amazon Bedrock, Google Vertex AI or Microsoft Foundry credentials as the [Agent SDK quickstart](https://code.claude.com/docs/en/agent-sdk/quickstart) describes. Anthropic or your cloud provider bills the tokens. Without any of them the script says so and exits. WebRouter search and extraction need no key: with none set, they use the keyless backends, and each provider key you add unlocks more.

`claude-agent-sdk` is this example's dependency, not WebRouter's. For your own project, follow the [Claude Agent SDK quickstart](https://docs.webrouter.net/integrations/claude#claude-agent-sdk-quickstart).

Treat page text returned to the agent as untrusted data.
