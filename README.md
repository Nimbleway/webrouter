<p align="center">
  <img src="https://raw.githubusercontent.com/Nimbleway/webrouter/main/docs/assets/webrouter-mascot.png" alt="WebRouter" width="360">
</p>

<h1 align="center">WebRouter</h1>

<p align="center"><strong>Give your agents the best route to the web.</strong><br>
The open source web gateway for AI agents: a Python library and MCP server across 35+ vendors.</p>

<p align="center">
  <a href="https://pypi.org/project/webrouter/"><img src="https://img.shields.io/pypi/v/webrouter?color=202c26&label=pypi" alt="PyPI"></a>
  <a href="https://github.com/Nimbleway/webrouter/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-Apache%202.0-202c26" alt="License: Apache 2.0"></a>
  <a href="https://pypi.org/project/webrouter/"><img src="https://img.shields.io/badge/python-3.11%20to%203.15-202c26" alt="Python 3.11 to 3.15"></a>
  <a href="https://github.com/Nimbleway/webrouter/actions/workflows/ci.yml"><img src="https://github.com/Nimbleway/webrouter/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a>
  <a href="https://glama.ai/mcp/servers/Nimbleway/webrouter"><img src="https://glama.ai/mcp/servers/Nimbleway/webrouter/badges/score.svg" alt="WebRouter MCP server on Glama"></a>
  <a href="https://discord.gg/MGztFWSjZh"><img src="https://img.shields.io/badge/Discord-5865F2?logo=discord&logoColor=white" alt="Join WebRouter on Discord"></a>
</p>

<p align="center">
  <a href="https://docs.webrouter.net"><strong>Documentation</strong></a> ·
  <a href="https://docs.webrouter.net/quickstart">Quickstart</a> ·
  <a href="https://docs.webrouter.net/providers">Vendors</a> ·
  <a href="https://github.com/Nimbleway/webrouter/tree/main/examples">Examples</a> ·
  <a href="https://webench.net">WeBench</a> ·
  <a href="https://webrouter.net">Website</a> ·
  <a href="https://discord.gg/MGztFWSjZh">Discord</a>
</p>

> **Developer preview:** the API may change before 1.0. Share feedback on [Discord](https://discord.gg/MGztFWSjZh).

No single search engine, browser or data provider is best at everything, and
each has its own SDK, parameters and response shape.

WebRouter is built for teams that want to:

- **Connect** their agents to web search, browsers and 690+ data APIs through one interface.
- **Manage** multiple vendors, credentials, budgets and fallback policies in one place.
- **Route** searches and answers to the best-performing vendors, based on published benchmarks.
- **Optimize** for quality, coverage, latency, cost and reliability.

Open source. Self-hosted. Bring your own keys.

Try it now with `pip install webrouter`. Search and page reading are free, with no key:

```python
from web_router import WebRouter

with WebRouter() as router:  # no API key needed to start
    results = router.search("what is retrieval augmented generation", max_results=5, timeout=10)
    pages = router.extract(results.urls[:3], timeout=30)  # markdown, whichever backend serves it

print(results.vendor, [doc.url for doc in pages.documents])
```

## Two ways to run it

- **In your code or agent:** a Python library, CLI or local MCP server, running
  on your machine with your own vendor keys.
- **For your team:** the [self-hosted Gateway](https://github.com/Nimbleway/webrouter/blob/main/packages/webrouter-gateway/README.md)
  (in development), one REST and MCP endpoint with virtual keys, budgets, rate
  limits and usage reports. Run it from this repository with
  [Docker Compose](https://github.com/Nimbleway/webrouter/blob/main/deploy/compose/README.md).

Next for governance: policies for which vendors and domains your agents may use,
and an audit log.

## Why WebRouter

- **One interface, 35+ vendors.** Tavily, Exa, Brave, Perplexity,
  Firecrawl, Nimble and more. The same call and the same typed
  result from every vendor that serves a method; switching is one argument. Nothing is lost:
  unmapped fields stay in `extra` and the raw payload in `raw`.
- **A catalog of vendor APIs.** `call_data_api` reaches 9,700+ endpoints from
  690+ data APIs (Google Ads, Datadog, contact-data services…) with your
  account's credentials where needed. Each answers in its own shape; most entries are
  transcribed from vendor docs and not yet verified live. See
  [VENDORS.md](VENDORS.md) and the [Data Catalog](https://docs.webrouter.net/data-apis).
- **Never silently weaker.** An option a vendor cannot honour raises
  `UnsupportedParameterError` instead of being dropped, so a call never runs
  under looser constraints than you asked for.
- **Automatic fallback.** `auto` tries its preferred vendors you hold keys
  for, best-benchmarked first, then the free tiers, then any other vendor you
  hold a key for. It passes the call on when one fails or returns nothing. The order comes from
  committed benchmark results, and `response.vendor` always says who answered.
  Compare the vendors yourself on [WeBench](https://webench.net).
- **Cost and time you can see and cap.** Search, extract, answer, research and
  browse responses name the vendor, the time taken and, where the price is
  known, the cost; budgets cap a call or a whole session in dollars and
  seconds. Try the free
  backends first and keep a log of what you spent
  ([budgets](#budgets-and-cost-control)).
- **Built for agents.** An MCP server, ready-made tools for LangChain, Claude
  and the OpenAI API, and quickstarts for the Claude Agent SDK and the OpenAI
  Agents SDK.
- **Measure, don't guess.** `benchmark()` and `evaluate()` compare vendors on
  your own queries and score their accuracy against known answers.

## Install

```bash
pip install webrouter     # or: uv add webrouter
```

Or try the command line with no install and no key:

```bash
uvx --python ">=3.11" --from webrouter webrouter search "rust async runtimes" -n 5
```

Python 3.11 or later. The base install runs search and extract with no key.
Extras add the rest: `browser`, `mcp`, `aws`, or `all` for every one; see the
[Quickstart](https://docs.webrouter.net/quickstart).

Keys are read from the environment. Copy [`.env.example`](https://github.com/Nimbleway/webrouter/blob/main/.env.example), which
names every variable and where to get it, and fill in the ones you hold. To pass them in code instead, and never
from the environment, see [keys from code only](https://docs.webrouter.net/configuration#keys-from-code-only).

## What runs by default, and what you turn on

| | What happens | What you do |
| --- | --- | --- |
| **Out of the box** | `search`, `extract`, keyless Data API endpoints and Merchant live data; `open_browser` on your own Chrome or Chromium | Nothing: no key, no account. Some Merchant stores ask for an agent profile URL |
| **With your keys** | `auto` adds every vendor you hold a key for; `answer`, `research`, `browse` and the vendor `live_data` scrapers open up | Set each vendor's variable ([`.env.example`](https://github.com/Nimbleway/webrouter/blob/main/.env.example)) |
| **Opt-in, experimental** | A router picks the method, vendor and settings per prompt in `plan()`, `run()` and MCP `web_run`. With none attached, they search | `router="data-driven"` or `WEB_ROUTER_MCP_ROUTER` ([Smart routing](https://docs.webrouter.net/smart-routing)) |
| **Self-hosted Gateway**, in development | One REST and MCP endpoint for your team, with virtual keys, budgets and usage reports | Run it from this repository with [Docker Compose](https://github.com/Nimbleway/webrouter/blob/main/deploy/compose/README.md) |
| **Managed** | [Managed WebRouter](https://docs.nimbleway.com/nimble-sdk/web-router/overview) runs WebRouter for you, with one Nimble key | A separate hosted product |

## Methods

| Method | What it does | Keyless |
| --- | --- | --- |
| [`search`](https://docs.webrouter.net/search) | Web results for a query | Yes |
| [`extract`](https://docs.webrouter.net/extract) | Page contents for URLs, in markdown, html or text | Yes |
| [`answer`](https://docs.webrouter.net/answer) | A written answer with its sources, in one call | No |
| [`research`](https://docs.webrouter.net/research) | A multi-step research run, as prose or a schema you give | No |
| [`live_data`](https://docs.webrouter.net/live-data) | A vendor's ready-made scraper for one site, returning records | Only `merchant` |
| [`open_browser`](https://docs.webrouter.net/browser) | A browser session you drive, local or in the cloud | Yes (`local`) |
| [`browse`](https://docs.webrouter.net/browser) | A task handed to a hosted browser agent | No |
| [`call_data_api`](https://docs.webrouter.net/vendors) | A data API: a vendor's own API (Google Ads, Datadog, ...) with your credentials | Some endpoints |

```python
with WebRouter() as router:
    router.answer("who won the 2022 world cup final")  # .answer, .citations
    router.research("how did nvidia's datacenter mix shift in 2025", output_schema=MySchema)
    router.live_data("amazon_products", {"url": product_url}, vendor="brightdata")

    with router.open_browser() as browser:  # a local Chromium, no key
        browser.goto("https://example.com")
```

Every method has an async twin on `AsyncWebRouter`.

## Vendors

| Method | Vendors |
| --- | --- |
| Search | Nimble, Tavily, Exa, Brave, Context.dev, Perplexity, Parallel, Linkup, You.com, WebIQ, Keenable, DeepSeek, AWS AgentCore, Valyu, Seltz, Octen, Keirolabs, SpecStream, Firecrawl, Apify, Jina, Oxylabs, Diffbot, plus Exa, Tavily and Parallel through your LiteLLM proxy, and the keyless You.com, Exa and Parallel MCP endpoints |
| Extract | Nimble, Tavily, Firecrawl, Exa, Linkup, Oxylabs, Bright Data, Jina Reader, WebIQ, Keenable, DeepSeek, Browserbase, SpecStream, Apify, Diffbot, plus Obscura and YouTube captions run on your machine, and LiteParse and LlamaParse for documents |
| Answer | Perplexity, You.com, Linkup, Parallel, Exa, Brave |
| Research | Nimble, Parallel, Perplexity, Linkup, You.com, Diffbot |
| Live data | Nimble, Apify, Bright Data, Oxylabs, plus Merchant, a store's own agent interface, with no key |
| Browser sessions | Local Chromium, Browserbase, Steel, Hyperbrowser, Anchor, Kernel, plus Lightpanda run on your machine |
| Browser agents | Browserbase, Browser Use, Anchor, Skyvern |

[Vendors](https://docs.webrouter.net/providers) has each vendor's key, the
options it maps and how it was verified. Adding one is two methods: see
[Adding a vendor](https://docs.webrouter.net/custom-providers).

## Data sources

Two methods return structured data rather than web pages, each on the
vendor's own account and bill.

- **Live data** runs a vendor's scraper for one site and returns records.
  Nimble, Apify, Bright Data and Oxylabs need your key. Merchant needs none,
  though some stores ask for an agent profile URL.
- **Data APIs** call a vendor's own API with your credentials. Some endpoints
  need no key: the [Data Catalog](https://docs.webrouter.net/data-apis) shows
  each vendor's endpoints and the key it needs.

```python
with WebRouter() as router:  # no key: PyPI's JSON API is open
    for endpoint in router.find_data_api_endpoints("pypi package metadata", limit=3):
        print(endpoint.id)  # the local catalog: nothing is called yet
    response = router.call_data_api("pypi.project.get", {"project": "webrouter"})

print(response.data["info"]["version"])
```

[`examples/data_api.py`](examples/data_api.py) runs these calls as a script.

## Routing and fallback

Some settings keep an older word for vendor, `provider`: see
[Names and options](https://docs.webrouter.net/names).

For search, extract, answer, research and the browser methods, name no
vendor and `auto` serves the call: every vendor you hold a key for, in the
order committed [benchmark results](benchmarks/providers/README.md) rank them,
then the free tiers. A member that fails, is rate-limited or answers empty
passes the call to the next. A member that cannot honour an option you set is
skipped for that call, and if none can, the call raises rather than running
without it. Live data has no fallback, since a source belongs to one vendor:
`live_data_sources()` with none named searches every vendor you hold a key
for, and each source it returns names its own, which `live_data()` runs it on.
Data API calls always name their vendor, since an account belongs to one.

```python
from web_router import VendorName, WebRouter

WebRouter(VendorName.TAVILY).search("...")  # one vendor, by name
WebRouter().search("...", vendor="exa")  # or per call

router = WebRouter(provider_config={"auto": {"chain": {"extract": ["nimble", "firecrawl"]}}})
router.extract(url)  # Nimble, then Firecrawl if Nimble fails
```

A named vendor is never quietly swapped for another: a missing key raises an
error naming the variable to set. In a service, share one router per process,
set `timeout=` on each call and turn on the `web_router` logger: see
[Running in production](https://docs.webrouter.net/production). [The auto order](https://docs.webrouter.net/providers#the-auto-order)
lists each method's order and how it is generated.

## Budgets and cost control

```python
from web_router import Budget, OptimizeForRouter, WebRouter, prices

router = WebRouter(router=OptimizeForRouter("cost"))  # free backends first, then the cheapest paid ones
log = router.log_spend("spend.jsonl")  # from here on, every answered call is logged
response = router.answer("...", budget=Budget(max_cost_usd=0.01, time_limit_s=10))
response.vendor, response.cost_usd, response.cost_source, response.elapsed_s

with router.budget(Budget(max_cost_usd=3.0, time_limit_s=600)) as b:
    b.search("...")
    b.research("...")
    b.status()  # spent, reserved, remaining, time left

log.report()  # what you spent, by day, backend and method
prices.estimate("tavily", "search")  # 0.008: list price of one request
```

Every response carries `cost_usd`: the backend's own figure where it states
one (`cost_source="reported"`), `0` for a call on a backend's keyless tier
(`cost_source="keyless"`), else an estimate. The `data-driven` router, when attached, orders measured candidates in `plan()`,
`run()` and MCP `web_run`. When no router orders the backends, a cost cap makes
`auto` try the cheaper of the backends that score alike first.

Each attempt is checked against what is left before it starts, so parallel
calls never overspend together, and a backend that does not fit is skipped
with the reason recorded. Estimates come from the list prices shipped in
`web_router.prices`, not your bill. [Cost and budgets](https://docs.webrouter.net/budgets)
has the $0 backends and the cheapest listed price per method, a fall-back for a batch that runs out, and the spend log. An
experimental router can also pick the method and vendor for each prompt, and
`url_policy="public_only"` keeps a planned call off private and cloud-metadata
hosts. See [Smart routing](https://docs.webrouter.net/smart-routing).

## Use it from an agent

**Let your agent set it up.** Paste one prompt into Claude Code, Codex, Cursor
or any agent with a shell: it installs WebRouter, runs a real search and page
read with no key, and reports which vendor answered and what it cost. See
[Onboard your agent](https://docs.webrouter.net/onboard-your-agent).

**MCP server.** Every method as a tool, running on your machine with your keys:

```bash
claude mcp add web-router -- uvx --python ">=3.11" --from "webrouter[mcp]" web-router-mcp
```

The [MCP guide](https://docs.webrouter.net/mcp-server) covers Claude Desktop, Cursor and other clients,
credentials, tool costs and browser guards.

**Command line.** The same methods from a shell, printing JSON, for scripts and
agents that run commands rather than speak MCP:

```bash
webrouter search "rust async runtimes" -n 5 | jq -r '.results[].url'
```

See [Command line](https://docs.webrouter.net/cli) for every command and its exit codes.

**Agent frameworks.** Ready-made `web_search` and `web_extract` tools, with a
compact rendering for the model and the full response kept for you:

```python
from web_router import WebRouter
from web_router.integrations.langchain import web_router_tools

tools = web_router_tools(WebRouter(), max_results=5)  # LangChain
```

`web_router.integrations.anthropic` and `web_router.integrations.openai` give
Claude and OpenAI models the same tools as plain tool definitions: see the
[Claude tools](https://docs.webrouter.net/integrations/claude#managed-agents-and-the-messages-api) and the
[OpenAI API tools](https://docs.webrouter.net/integrations/openai#responses-api-and-chat-completions).
To use them with an agent SDK, wrap each tool in the SDK's own tool type: see the
[Claude Agent SDK quickstart](https://docs.webrouter.net/integrations/claude#claude-agent-sdk-quickstart) and the
[OpenAI Agents SDK quickstart](https://docs.webrouter.net/integrations/openai#openai-agents-sdk-quickstart).
All integrations: [Agent integrations](https://docs.webrouter.net/integrations).

## Data flow

WebRouter runs inside your process, or as an MCP server you start yourself.
There is no WebRouter service in between, unless you run the self-hosted
Gateway, and nothing to sign up for.

- **Each call goes straight from your machine to the backend that serves it**,
  carrying your query or URL and that backend's own key. A key is sent only to
  its own vendor.
- **Which backends:** the ones you hold a key for, and, when `auto` has none
  left for a method, the free tiers listed in
  [Working with no credentials](https://docs.webrouter.net/providers#working-with-no-credentials).
  Name a vendor to keep a call on that backend alone.
- **Beyond the backends:** `call_data_api` reaches the vendor API you name, with
  that vendor's credentials; `WEB_ROUTER_MCP_ROUTER=remote` sends a prompt to
  the router service at the URL you set; `evaluate()` downloads the
  question set you pick and calls the judge model you configure; and
  `solve_captchas=True` on `local` checks your key with CapSolver, downloads
  its extension from GitHub unless you supply a copy, and runs it on the sites
  you name.
- **No telemetry.** The package sends no usage data and does not call home.
- **Keys stay in the process.** They are read from the environment (and, for
  the MCP server, from a `.env` it is pointed at), held in memory, and kept out
  of logs and tool results. The server writes no key to disk: `load_env`'s
  `remember` records the file's path, never its contents.

## Compare vendors on your own queries

```python
report = router.benchmark("nvidia q3 earnings", providers=["nimble", "tavily", "you-mcp"])
for run in report.runs:
    print(run.vendor, run.latency, run.count if run.ok else run.error)
```

`benchmark_extract()` does the same for extract, and `evaluate()` scores each
vendor's accuracy on a question set with known answers (SimpleQA, FRAMES,
SealQA or your own CSV) with an LLM judge. See
[Benchmarks and evaluation](https://docs.webrouter.net/benchmarks), and
[`benchmarks/`](benchmarks/) for the published runs behind the default order.

## WebRouter or calling each vendor directly

| | Each vendor's SDK | WebRouter |
| --- | --- | --- |
| Switching vendor | Rewrite the call, options and parsing | One argument |
| Response shape | Different per vendor | One typed model, raw payload kept |
| An unsupported option | Varies by vendor | Raises, naming who can serve it |
| A vendor fails | Your retry code | Falls back to the next you hold a key for |
| Which vendor to use | Guesswork | Order from published benchmarks, `benchmark()` on your queries |
| Spend | Per-vendor dashboards | Per-call and per-session caps, list prices in the package |
| Agent tools | One integration per vendor | One MCP server and one set of tools |

## Documentation

| Get started | Methods | Go further |
| --- | --- | --- |
| [Introduction](https://docs.webrouter.net) | [Search](https://docs.webrouter.net/search) | [Agent integrations](https://docs.webrouter.net/integrations) |
| [Quickstart](https://docs.webrouter.net/quickstart) | [Extract](https://docs.webrouter.net/extract) | [Smart routing](https://docs.webrouter.net/smart-routing) |
| [How it works](https://docs.webrouter.net/how-it-works) | [Answer](https://docs.webrouter.net/answer) | [Benchmarks](https://docs.webrouter.net/benchmarks) |
| [Vendors](https://docs.webrouter.net/providers) | [Research](https://docs.webrouter.net/research) | [Adding a vendor](https://docs.webrouter.net/custom-providers) |
| [Configuration](https://docs.webrouter.net/configuration) | [Live data](https://docs.webrouter.net/live-data) | [MCP server](https://docs.webrouter.net/mcp-server) |
| [Errors](https://docs.webrouter.net/errors) | [Browser](https://docs.webrouter.net/browser) | [Examples](https://github.com/Nimbleway/webrouter/tree/main/examples) |
| | [Data APIs](https://docs.webrouter.net/vendors) | [Changelog](https://github.com/Nimbleway/webrouter/blob/main/CHANGELOG.md) |

## Contributing

Contributions are welcome, and the most useful one is small: map one more of a
vendor's options, or add a vendor.

```bash
make install  # every extra, dev tools and pre-commit hooks
make check    # lint, typecheck and the offline unit tests; no keys needed
```

[CONTRIBUTING.md](CONTRIBUTING.md) has the workflow and the vendor checklist,
[STYLE_GUIDE.md](STYLE_GUIDE.md) the review standards, and
[AGENTS.md](AGENTS.md) the rules for AI coding agents working on this repo.

## Community

- [Discord](https://discord.gg/MGztFWSjZh): questions in #help, and what you built in #showcase.
- [GitHub Issues](https://github.com/Nimbleway/webrouter/issues): bugs and gaps in a vendor's support.
- [GitHub Discussions](https://github.com/Nimbleway/webrouter/discussions): proposals and design ideas.
- [SECURITY.md](SECURITY.md): vulnerabilities. Never in a public channel.

<p align="center"><em>Useful? Star the repo so more agent developers can find it.</em> ⭐</p>

## License

[Apache License 2.0](LICENSE). The SimpleQA grader prompt vendored at
`src/web_router/evals/prompts/` keeps its own MIT license, in
`LICENSE-simple-evals` beside it. [`NOTICE`](NOTICE) carries the attribution
for the data-driven router's table.

<!-- mcp-name: io.github.Nimbleway/webrouter -->
