# Read release notes with the Claude Agent SDK and WebRouter

This example uses WebRouter with the [Claude Agent SDK](https://code.claude.com/docs/en/agent-sdk/overview). It turns WebRouter's search and extract tools into Agent SDK tools with `@tool`, serves them from an in-process MCP server, and `query()` runs the agent loop. The agent finds the official Python 3.14 What's New page, reads it, and cites one new feature with the page URL.

Each tool takes its name, description and input schema from `WebRouterTools.definitions()` and runs through `WebRouterTools.acall()`, so the agent reads the same compact results, URL checks and error text as the [Messages API and Managed Agents tools](https://docs.webrouter.net/integrations/claude#managed-agents-and-the-messages-api). `tools.guide()` is the system prompt. The options turn off Claude's built-in tools, so it searches and reads only through WebRouter, and ignore your local Claude Code settings.

From the repository root, run with [uv](https://docs.astral.sh/uv/):

```sh
export ANTHROPIC_API_KEY=...
uv run examples/claude_agent_sdk/release_notes.py
```

The script pins `claude-agent-sdk` 0.2.189 and WebRouter 0.17.0. The SDK installs with the Claude Code CLI it runs on, so you need no separate install.

**Claude.** The model needs `ANTHROPIC_API_KEY`, or Amazon Bedrock, Google Vertex AI or Microsoft Foundry credentials as the [Agent SDK quickstart](https://code.claude.com/docs/en/agent-sdk/quickstart) describes. Anthropic bills the tokens; the script prints the run's cost at the end. Without a key the script says so and exits.

**WebRouter.** Search and extraction need no key: with none set, they use the keyless backends, and each provider key you add unlocks more.

The output lists the tool calls the agent made, then its answer and the Claude cost.

`claude-agent-sdk` is this example's dependency, not WebRouter's. For your own project, follow the [Claude Agent SDK quickstart](https://docs.webrouter.net/integrations/claude#claude-agent-sdk-quickstart).

Treat page text returned to the agent as untrusted data.
