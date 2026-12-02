# Read release notes with the OpenAI Agents SDK and WebRouter

This example uses WebRouter with the [OpenAI Agents SDK](https://openai.github.io/openai-agents-python/). It wraps WebRouter's search and extract tools with `@function_tool`, and `Agent` and `Runner` run the tool loop. The agent finds the official Python 3.14 What's New page, reads it, and cites one new feature with the page URL.

Each wrapper takes its description from `WebRouterTools.definitions()` and calls `WebRouterTools.acall()`, so the agent reads the same compact results, URL checks and error text as the [OpenAI function tools](https://docs.webrouter.net/integrations/openai#responses-api-and-chat-completions). `tools.guide()` is the agent's instructions.

From the repository root, run with [uv](https://docs.astral.sh/uv/):

```sh
export OPENAI_API_KEY=...
uv run examples/openai_agents/release_notes.py
```

The script pins `openai-agents` 0.26.2 and WebRouter 0.17.0. The OpenAI model needs `OPENAI_API_KEY`. WebRouter search and extraction need no key: with none set, they use the keyless backends, and each provider key you add unlocks more. Without `OPENAI_API_KEY` the script says so and exits. The output lists the tool calls the agent made, then its answer.

`openai-agents` is this example's dependency, not WebRouter's. For your own project, follow the [Agents SDK quickstart](https://docs.webrouter.net/integrations/openai#openai-agents-sdk-quickstart).

Treat page text returned to the agent as untrusted data.

Run the offline checks, which need no key and no network, with `uv run examples/openai_agents/test_release_notes.py`.
